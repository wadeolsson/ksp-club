#!/usr/bin/env python3
"""
KSP CLUB live session relay.

A session is a handful of players who have agreed to sit in the same subspace
and fly at the same time. This relay is the only thing standing between them:
it accepts TCP connections, keeps track of who is present, and forwards each
player's vessel telemetry to everyone else.

Deliberately small and deliberately disposable. The durable state of the club
still lives in the git ledger and the weekly merge; a session produces nothing
the merge depends on. If the relay dies mid-session you lose the session, not
the universe. That is the whole reason it is safe for this to be simple.

Protocol
--------
Newline-delimited JSON, one object per line, in both directions. No WebSocket
handshake, because KSP's Mono runtime is unreliable about those.

Client -> relay
    {"t": "hello",  "player": "wade", "agency": "...", "ut": 651101.3,
     "key": "<session key>"}
    {"t": "state",  "ut": 651130.0, "vessels": [ ...orbit records... ]}
    {"t": "chat",   "text": "burning in 30s"}
    {"t": "bye"}

Relay -> client
    {"t": "welcome", "you": "wade", "peers": [{"player":..., "agency":..., "ut":...}]}
    {"t": "join",    "player": "kent", "agency": "Project Nominal", "ut": ...}
    {"t": "leave",   "player": "kent"}
    {"t": "state",   "player": "kent", "ut": ..., "vessels": [...]}
    {"t": "chat",    "player": "kent", "text": "..."}
    {"t": "drift",   "worst": 412.0, "peers": {"wade": 0.0, "kent": 412.0}}
    {"t": "error",   "reason": "..."}

Running it
----------
    python3 relay.py --key ourclub

Then each player points the plugin at the host's Tailscale address, e.g.
100.x.y.z:8787. Tailscale handles NAT traversal, so players in different
houses connect with no port forwarding.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
from dataclasses import dataclass, field


DEFAULT_PORT = 8787

# A client that sends nothing at all for this long is considered gone. KSP can
# stutter hard during scene loads, so this is generous.
IDLE_TIMEOUT = 90.0

# Refuse absurd frames rather than buffering them.
MAX_LINE_BYTES = 512 * 1024

# How often to tell everyone how far apart their clocks have drifted.
DRIFT_INTERVAL = 10.0


@dataclass
class Peer:
    player: str
    agency: str
    writer: asyncio.StreamWriter
    ut: float = 0.0
    last_seen: float = field(default_factory=time.monotonic)
    vessels: list = field(default_factory=list)

    def summary(self) -> dict:
        return {"player": self.player, "agency": self.agency, "ut": self.ut}


class Relay:
    def __init__(self, key: str = "", verbose: bool = True):
        self.key = key
        self.verbose = verbose
        self.peers: dict[str, Peer] = {}

    # -- plumbing ---------------------------------------------------------

    def log(self, message: str) -> None:
        if self.verbose:
            print(f"[{time.strftime('%H:%M:%S')}] {message}", flush=True)

    async def send(self, peer: Peer, payload: dict) -> None:
        try:
            peer.writer.write((json.dumps(payload) + "\n").encode("utf-8"))
            await peer.writer.drain()
        except (ConnectionError, RuntimeError):
            pass  # reaped on their own read loop

    async def broadcast(self, payload: dict, exclude: str = "") -> None:
        for player, peer in list(self.peers.items()):
            if player == exclude:
                continue
            await self.send(peer, payload)

    # -- session state ----------------------------------------------------

    def drift_report(self) -> dict:
        """How far apart everyone's clocks are, in seconds."""
        if not self.peers:
            return {"t": "drift", "worst": 0.0, "peers": {}}
        uts = {p.player: p.ut for p in self.peers.values()}
        spread = max(uts.values()) - min(uts.values()) if len(uts) > 1 else 0.0
        return {"t": "drift", "worst": spread, "peers": uts}

    async def drop(self, peer: Peer, reason: str) -> None:
        if self.peers.get(peer.player) is not peer:
            return
        del self.peers[peer.player]
        self.log(f"{peer.player} left ({reason}) — {len(self.peers)} in session")
        await self.broadcast({"t": "leave", "player": peer.player})
        try:
            peer.writer.close()
        except Exception:
            pass

    # -- connection handling ----------------------------------------------

    async def handle(self, reader: asyncio.StreamReader,
                     writer: asyncio.StreamWriter) -> None:
        addr = writer.get_extra_info("peername")
        peer: Peer | None = None

        try:
            # First line must be a hello.
            line = await asyncio.wait_for(
                reader.readline(), timeout=20.0
            )
            if not line:
                return

            hello = self._parse(line)
            if hello is None or hello.get("t") != "hello":
                await self._reject(writer, "expected hello")
                return

            if self.key and hello.get("key", "") != self.key:
                self.log(f"rejected {addr}: bad session key")
                await self._reject(writer, "bad session key")
                return

            player = str(hello.get("player", "")).strip()
            if not player:
                await self._reject(writer, "no player id")
                return

            # A reconnect replaces the old connection rather than being refused;
            # KSP drops its socket on every scene change.
            if player in self.peers:
                await self.drop(self.peers[player], "reconnected")

            peer = Peer(
                player=player,
                agency=str(hello.get("agency", "")),
                writer=writer,
                ut=_as_float(hello.get("ut")),
            )

            others = [p.summary() for p in self.peers.values()]
            self.peers[player] = peer
            self.log(f"{player} joined from {addr} — {len(self.peers)} in session")

            await self.send(peer, {"t": "welcome", "you": player, "peers": others})
            await self.broadcast(
                {"t": "join", **peer.summary()}, exclude=player
            )
            await self.broadcast(self.drift_report())

            await self._pump(reader, peer)

        except asyncio.TimeoutError:
            self.log(f"{addr} timed out before saying hello")
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            if peer is not None:
                await self.drop(peer, "disconnected")
            else:
                try:
                    writer.close()
                except Exception:
                    pass

    async def _pump(self, reader: asyncio.StreamReader, peer: Peer) -> None:
        while True:
            try:
                line = await asyncio.wait_for(
                    reader.readline(), timeout=IDLE_TIMEOUT
                )
            except asyncio.TimeoutError:
                await self.drop(peer, "idle")
                return

            if not line:
                return
            if len(line) > MAX_LINE_BYTES:
                await self.send(peer, {"t": "error", "reason": "frame too large"})
                continue

            msg = self._parse(line)
            if msg is None:
                continue

            peer.last_seen = time.monotonic()
            kind = msg.get("t")

            if kind == "state":
                peer.ut = _as_float(msg.get("ut"), peer.ut)
                peer.vessels = msg.get("vessels") or []
                await self.broadcast(
                    {
                        "t": "state",
                        "player": peer.player,
                        "ut": peer.ut,
                        "vessels": peer.vessels,
                    },
                    exclude=peer.player,
                )

            elif kind == "chat":
                text = str(msg.get("text", ""))[:500]
                if text:
                    await self.broadcast(
                        {"t": "chat", "player": peer.player, "text": text}
                    )

            elif kind == "bye":
                await self.drop(peer, "said goodbye")
                return

    async def _reject(self, writer: asyncio.StreamWriter, reason: str) -> None:
        try:
            writer.write((json.dumps({"t": "error", "reason": reason}) + "\n").encode())
            await writer.drain()
            writer.close()
        except Exception:
            pass

    @staticmethod
    def _parse(line: bytes) -> dict | None:
        try:
            value = json.loads(line.decode("utf-8").strip())
        except (ValueError, UnicodeDecodeError):
            return None
        return value if isinstance(value, dict) else None

    # -- periodic ---------------------------------------------------------

    async def drift_loop(self) -> None:
        while True:
            await asyncio.sleep(DRIFT_INTERVAL)
            if len(self.peers) > 1:
                await self.broadcast(self.drift_report())


def _as_float(raw, default: float = 0.0) -> float:
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


async def serve(host: str, port: int, key: str, verbose: bool = True) -> None:
    relay = Relay(key=key, verbose=verbose)
    server = await asyncio.start_server(relay.handle, host, port)
    drift = asyncio.ensure_future(relay.drift_loop())

    where = ", ".join(str(s.getsockname()) for s in server.sockets or [])
    relay.log(f"KSP CLUB relay listening on {where}")
    relay.log(
        "Players connect with the host's Tailscale address, e.g. 100.x.y.z:"
        f"{port}"
    )
    if not key:
        relay.log("WARNING: no --key set, anyone who can reach this port can join")

    try:
        async with server:
            await server.serve_forever()
    finally:
        drift.cancel()


def main() -> None:
    parser = argparse.ArgumentParser(description="KSP CLUB live session relay")
    parser.add_argument("--host", default="0.0.0.0",
                        help="interface to bind (default: all)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--key", default="",
                        help="shared session key players must send")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()

    try:
        asyncio.run(serve(args.host, args.port, args.key, not args.quiet))
    except KeyboardInterrupt:
        print("\nrelay stopped")


if __name__ == "__main__":
    main()
