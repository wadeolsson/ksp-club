# Live sessions

Most of KSP CLUB is asynchronous: you play when you want, submit, and the merge
reconciles everyone. A *live session* is the opposite — two or more players
flying at the same time, seeing each other move.

Both rest on the same idea. A **subspace** is the universe time your save sits
at. Normally everyone has their own and the merge projects the rest of the club
into it. A live session is just several players agreeing to occupy *one*
subspace at once.

## What a session does and does not do

Live sessions carry KSP's **on-rails** state: orbits, situations, bodies,
altitudes. That state is pure Keplerian motion, fully deterministic, and
describable in a handful of numbers — which is why it can be exchanged
reliably over an ordinary socket.

They deliberately do **not** synchronise physics inside the 2.5 km bubble, and
they never spawn another player's craft into your save. Docking with a friend's
station is not possible this way, and attempting it is what makes every other
KSP multiplayer mod fragile.

That boundary is the point:

- the **ledger** — the git repo and the weekly merge — owns everything durable:
  ownership, funds, tech, Kerbals, who did what first
- a **session** owns nothing, and is allowed to fail

If the relay dies mid-session you lose the session, not the universe.

## Running a session

### 1. Get everyone into the same subspace

```bash
ksp-club rendezvous wade kent
```

The group meets at whoever is furthest ahead, because time only moves forward
and nothing that has already happened can be un-happened. Run the merge, and
everyone named pulls their new save.

Check it took:

```bash
ksp-club subspaces
```

### 2. One player runs the relay

```bash
python3 live/relay.py --key pick-a-shared-word
```

No dependencies beyond the Python standard library. It listens on port 8787.

### 3. Everyone else points at it

In `GameData/KSPClubPlugin/PluginData/player.cfg`:

```
liveHost = 100.x.y.z
livePort = 8787
liveKey  = pick-a-shared-word
```

### 4. Join

Space Centre → the KSP CLUB toolbar button → **Live Session** → **Join
session**.

The panel shows who is connected, what each of them is flying, and the clock
drift between you. Chat is in the same window.

## Playing from different houses

`liveHost` has to be an address the others can actually reach, which on a home
network it usually is not. Use [Tailscale](https://tailscale.com):

1. Everyone installs it and signs in
2. The host shares their tailnet with the others
3. The host runs `tailscale ip -4` and gives out that `100.x.y.z` address

Tailscale is a mesh VPN that handles NAT traversal, so this works between
houses with **no port forwarding and no router configuration** — which is
exactly where direct peer-to-peer setups normally die. The free Personal plan
covers six users with unlimited devices, so the club has room to double.

On a LAN, skip all of that and use the host's local IP.

### Making it always-on

The relay is a plain TCP server with no dependencies, so the same file runs
unchanged on a cheap VPS if you ever get tired of someone having to start it.
Set `liveHost` to the server's address and always use `--key`, since the port
would then be publicly reachable.

## Clock drift

The panel reports how far apart your clocks have come. Within a minute or so
you are effectively together. Hours apart and you are not really in the same
session any more — timewarp is the usual culprit, since warping is how a player
leaves everyone else behind.

There is no enforcement. Agreeing not to warp during a session is a social
rule, as it is in every other KSP multiplayer mod.

## Protocol

Newline-delimited JSON over TCP, both directions. No WebSocket handshake:
KSP's Mono runtime is unreliable about those, and this works everywhere.

| Direction | Message |
|---|---|
| client → relay | `hello` (player, agency, ut, key), `state` (ut, vessels), `chat`, `bye` |
| relay → client | `welcome` (peers), `join`, `leave`, `state`, `chat`, `drift`, `error` |

A repeat `hello` from the same player replaces the old connection rather than
being refused — KSP drops its socket on every scene change, so reconnecting is
the normal case, not an error.

Full message shapes are documented at the top of `relay.py`.
