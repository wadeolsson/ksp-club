"""
Integration tests for the live session relay.

These start a real relay on a real socket and talk to it over TCP, because the
things most likely to break — reconnects, partial frames, a peer vanishing —
only show up at that level.
"""

import asyncio
import json
import socket

import pytest

from live import relay as relay_mod


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def relay_test(coro):
    """
    Run an async test against a freshly started relay.

    The project has no pytest-asyncio, and a live session relay is not worth a
    new test dependency, so each test owns its own event loop and server.
    """

    def wrapper():
        async def run():
            port = _free_port()
            r = relay_mod.Relay(key="testkey", verbose=False)
            server = await asyncio.start_server(r.handle, "127.0.0.1", port)
            try:
                await coro((port, r))
            finally:
                server.close()
                await server.wait_closed()

        asyncio.run(asyncio.wait_for(run(), timeout=20))

    # Deliberately not functools.wraps: that would copy the coroutine's
    # signature and pytest would then hunt for a 'relay_server' fixture.
    wrapper.__name__ = coro.__name__
    wrapper.__doc__ = coro.__doc__
    return wrapper


class Client:
    """Minimal test client speaking the relay's line protocol."""

    def __init__(self, reader, writer):
        self.reader, self.writer = reader, writer

    @classmethod
    async def connect(cls, port):
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        return cls(reader, writer)

    async def send(self, **payload):
        self.writer.write((json.dumps(payload) + "\n").encode())
        await self.writer.drain()

    async def recv(self, timeout=2.0):
        line = await asyncio.wait_for(self.reader.readline(), timeout)
        return json.loads(line.decode()) if line else None

    async def recv_kind(self, kind, timeout=2.0):
        """Read until a message of this kind arrives, skipping others."""
        loop = asyncio.get_event_loop()
        deadline = loop.time() + timeout
        while loop.time() < deadline:
            msg = await self.recv(timeout=max(0.05, deadline - loop.time()))
            if msg is None:
                return None
            if msg.get("t") == kind:
                return msg
        raise AssertionError(f"no {kind!r} message within {timeout}s")

    async def expect_no_kind(self, kind, window=0.4):
        """Drain for a moment and assert nothing of this kind shows up."""
        loop = asyncio.get_event_loop()
        deadline = loop.time() + window
        while loop.time() < deadline:
            try:
                msg = await self.recv(timeout=max(0.05, deadline - loop.time()))
            except asyncio.TimeoutError:
                return
            if msg is None:
                return
            assert msg.get("t") != kind, f"unexpected {kind!r}: {msg}"

    async def hello(self, player, ut=0.0, key=""):
        await self.send(t="hello", player=player, agency=f"{player} Aerospace",
                        ut=ut, key=key)
        return await self.recv()

    async def close(self):
        try:
            self.writer.close()
        except Exception:
            pass


# --- joining -------------------------------------------------------------

@relay_test
async def test_hello_gets_a_welcome(relay_server):
    port, _ = relay_server
    c = await Client.connect(port)
    reply = await c.hello("wade", ut=1000.0, key="testkey")

    assert reply["t"] == "welcome"
    assert reply["you"] == "wade"
    assert reply["peers"] == []
    await c.close()


@relay_test
async def test_wrong_key_is_refused(relay_server):
    port, r = relay_server
    c = await Client.connect(port)
    reply = await c.hello("wade", key="wrong")

    assert reply["t"] == "error"
    assert "key" in reply["reason"]
    assert r.peers == {}
    await c.close()


@relay_test
async def test_missing_player_id_is_refused(relay_server):
    port, _ = relay_server
    c = await Client.connect(port)
    await c.send(t="hello", player="", key="testkey")
    reply = await c.recv()

    assert reply["t"] == "error"
    await c.close()


@relay_test
async def test_first_message_must_be_hello(relay_server):
    port, _ = relay_server
    c = await Client.connect(port)
    await c.send(t="state", ut=5.0, vessels=[])
    reply = await c.recv()

    assert reply["t"] == "error"
    await c.close()


@relay_test
async def test_second_player_sees_the_first_and_is_announced(relay_server):
    port, _ = relay_server
    a = await Client.connect(port)
    await a.hello("wade", ut=1000.0, key="testkey")

    b = await Client.connect(port)
    welcome = await b.hello("kent", ut=1000.0, key="testkey")

    assert [p["player"] for p in welcome["peers"]] == ["wade"]

    join = await a.recv_kind("join")
    assert join["player"] == "kent"
    assert join["agency"] == "kent Aerospace"

    await a.close()
    await b.close()


# --- telemetry -----------------------------------------------------------

@relay_test
async def test_state_is_forwarded_to_peers_but_not_echoed(relay_server):
    port, _ = relay_server
    a = await Client.connect(port)
    await a.hello("wade", key="testkey")
    b = await Client.connect(port)
    await b.hello("kent", key="testkey")
    await a.recv_kind("join")

    vessels = [{"id": 1, "name": "Rocket", "sma": 700000.0}]
    await b.send(t="state", ut=1234.5, vessels=vessels)

    got = await a.recv_kind("state")
    assert got["player"] == "kent"
    assert got["ut"] == 1234.5
    assert got["vessels"] == vessels

    # kent must not receive his own telemetry back. He may well receive other
    # traffic (drift reports), so assert on the kind rather than on silence.
    await b.expect_no_kind("state")

    await a.close()
    await b.close()


@relay_test
async def test_chat_reaches_everyone_including_the_sender(relay_server):
    port, _ = relay_server
    a = await Client.connect(port)
    await a.hello("wade", key="testkey")
    b = await Client.connect(port)
    await b.hello("kent", key="testkey")
    await a.recv_kind("join")

    await a.send(t="chat", text="burning in 30s")

    for client in (a, b):
        msg = await client.recv_kind("chat")
        assert msg["player"] == "wade"
        assert msg["text"] == "burning in 30s"

    await a.close()
    await b.close()


@relay_test
async def test_oversized_chat_is_truncated(relay_server):
    port, _ = relay_server
    a = await Client.connect(port)
    await a.hello("wade", key="testkey")
    b = await Client.connect(port)
    await b.hello("kent", key="testkey")
    await a.recv_kind("join")

    await a.send(t="chat", text="x" * 5000)
    msg = await b.recv_kind("chat")
    assert len(msg["text"]) == 500

    await a.close()
    await b.close()


@relay_test
async def test_malformed_json_does_not_kill_the_connection(relay_server):
    port, _ = relay_server
    a = await Client.connect(port)
    await a.hello("wade", key="testkey")
    b = await Client.connect(port)
    await b.hello("kent", key="testkey")
    await a.recv_kind("join")

    b.writer.write(b"{not json at all\n")
    await b.writer.drain()
    await b.send(t="chat", text="still here")

    msg = await a.recv_kind("chat")
    assert msg["text"] == "still here"

    await a.close()
    await b.close()


# --- clock drift ---------------------------------------------------------

@relay_test
async def test_drift_reports_the_spread_between_clocks(relay_server):
    port, r = relay_server
    a = await Client.connect(port)
    await a.hello("wade", ut=1000.0, key="testkey")
    b = await Client.connect(port)
    await b.hello("kent", ut=1400.0, key="testkey")

    report = r.drift_report()
    assert report["worst"] == pytest.approx(400.0)
    assert report["peers"] == {"wade": 1000.0, "kent": 1400.0}

    await a.close()
    await b.close()


@relay_test
async def test_drift_follows_state_updates(relay_server):
    port, r = relay_server
    a = await Client.connect(port)
    await a.hello("wade", ut=1000.0, key="testkey")
    b = await Client.connect(port)
    await b.hello("kent", ut=1000.0, key="testkey")
    await a.recv_kind("join")

    await b.send(t="state", ut=1900.0, vessels=[])
    await a.recv_kind("state")

    assert r.drift_report()["worst"] == pytest.approx(900.0)

    await a.close()
    await b.close()


@relay_test
async def test_single_player_has_no_drift(relay_server):
    port, r = relay_server
    a = await Client.connect(port)
    await a.hello("wade", ut=1000.0, key="testkey")

    assert r.drift_report()["worst"] == 0.0
    await a.close()


# --- leaving and reconnecting -------------------------------------------

@relay_test
async def test_bye_announces_a_departure(relay_server):
    port, _ = relay_server
    a = await Client.connect(port)
    await a.hello("wade", key="testkey")
    b = await Client.connect(port)
    await b.hello("kent", key="testkey")
    await a.recv_kind("join")

    await b.send(t="bye")
    leave = await a.recv_kind("leave")
    assert leave["player"] == "kent"

    await a.close()
    await b.close()


@relay_test
async def test_dropped_connection_announces_a_departure(relay_server):
    port, r = relay_server
    a = await Client.connect(port)
    await a.hello("wade", key="testkey")
    b = await Client.connect(port)
    await b.hello("kent", key="testkey")
    await a.recv_kind("join")

    b.writer.close()
    leave = await a.recv_kind("leave", timeout=3.0)

    assert leave["player"] == "kent"
    assert "kent" not in r.peers
    await a.close()


@relay_test
async def test_reconnect_replaces_the_old_connection(relay_server):
    """KSP drops its socket on every scene change, so this is the common case."""
    port, r = relay_server
    a = await Client.connect(port)
    await a.hello("wade", key="testkey")

    b1 = await Client.connect(port)
    await b1.hello("kent", ut=100.0, key="testkey")
    await a.recv_kind("join")

    b2 = await Client.connect(port)
    welcome = await b2.hello("kent", ut=200.0, key="testkey")

    assert welcome["t"] == "welcome"
    assert len([p for p in r.peers]) == 2
    assert r.peers["kent"].ut == 200.0

    # The new connection is the live one.
    await b2.send(t="chat", text="back")
    msg = await a.recv_kind("chat")
    assert msg["text"] == "back"

    await a.close()
    await b2.close()
