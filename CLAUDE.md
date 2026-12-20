# KSP CLUB — Claude Code Context

## What This Project Is

A two-component system for asynchronous multiplayer Kerbal Space Program 1.12.5. A group of players ("the club") each play their own save independently, submit it weekly, and a merge tool reconciles everyone's progress into a shared universe.

**Two repos:**
- `ksp-club` (this repo) — Python merger CLI + C# KSP plugin
- `ksp-club-saves` (private, `~/ksp-club-saves`) — save file storage

**Two components:**
- `merger/` — Python CLI tool run by the game master each week
- `plugin/` — C# KSP plugin installed by each player

**Current players:** wade (Octagon Aerospace), kent (Project Nominal), ed (Ed Aerospace)

## Architecture: The Two-Layer System

Every player save has two layers:

- **Persistent layer** (player-owned, never overwritten): their vessels, Kerbals, career progression (funds, science, tech tree, contracts, building levels, strategies)
- **Dynamic layer** (synced from universe each week): world-state scenarios (ROCs, resources, asteroids, CommNet, destructibles)

The merge pipeline:
1. Extract each player's persistent layer (using `KSPClubScenario.OWNED_VESSELS/OWNED_KERBALS` as primary ownership source, `playerID` field as fallback)
2. Resolve each player's **subspace** — their own target UT (see below)
3. Skip PRELAUNCH vessels; purge Debris older than 21 KSP days
4. Merge vessels + Kerbals; strip stock Kerbals (Jeb/Val/Bill/Bob) entirely
5. Rebuild each player's save = their persistent layer + the universe *projected
   into their subspace*

## Subspaces: per-player universe time

Players are **not** dragged to a single canonical UT. Each keeps their own clock
unless they ask to sync forward. `merge/subspace.py` owns this.

Rules:
1. **Time only moves forward.** A player is never rewound, in any mode. This is
   what makes the merge unconditionally safe — nothing already in a save can be
   un-happened.
2. A player may voluntarily sync forward to another's subspace. That is how two
   people get onto one clock for a live session.
3. A craft exists in your subspace only if it had launched by your UT
   (`lct <= target_ut`). Natural objects (`SpaceObject`) are exempt — asteroids
   are not launched, and KSP stores their orbital epoch at spawn time, often far
   in the future.

Sync modes, per player in `players.json`:

| `sync` | Effect |
|---|---|
| `free` | stay on your own clock (**default**, fully async) |
| `leading` | jump to whoever is furthest ahead (the old behaviour) |
| `<player_id>` | match that player's clock, forward only |

Also `maxAdvance` (seconds) to cap catch-up per merge, and `horizon`
(`strict`/`all`) to control whether a player who is far behind sees craft from
their future at all.

Projection is exact in both directions because `advance_vessel` propagates from
each ORBIT's own `EPH` epoch, so no separate backward code path is needed.

## Repository Layout

```
merger/
  sfs/
    parser.py        # .sfs → Node tree (Node class with values/children)
    serializer.py    # Node tree → .sfs
  merge/
    layers.py        # PERSISTENT/DYNAMIC_SCENARIOS, extract(), vessel transfer handling
                     #   Transaction (kind=fuel|launch); FuelTransaction is an alias
    subspace.py      # per-player UT: resolve() sync modes, project_vessels()
    launchsites.py   # home launch facility per agency, launch auditing
    time.py          # Kepler orbit advancement (BODY_MU table for all KSP bodies)
    vessels.py       # collect vessels, dedup by persistentId
    kerbals.py       # merge rosters, dedup names, exclude STOCK_KERBALS
    mods.py          # validate part names against modlist
    builder.py       # build() pipeline + _purge_old_debris()
  storage/
    git.py           # git pull/push on the saves repo
  cli.py             # merge, validate, status, distribute, add-player,
                     #   subspaces, sites, rendezvous commands

live/
  relay.py           # live session relay: TCP, newline-delimited JSON, stdlib only
  README.md          # running a session, Tailscale setup for cross-house play
  config.py          # saves repo path resolution, player registry

plugin/KSPClubPlugin/
  PlayerConfig.cs      # [MainMenu, persist=true] — config, save sync, vessel/Kerbal stamping,
                       #   main-menu new-save check, KnownPlayers + VesselOwnerCache population
  ClubScenario.cs      # ScenarioModule: OWNED_VESSELS + OWNED_KERBALS lists, saved in .sfs
  VesselTagger.cs      # [Flight] — onVesselCreate → ClaimVessel
  VesselProtection.cs  # [Flight+TrackStation] — block fly/recover/delete of non-owned vessels,
                       #   eject to tracking station if you enter flight with non-owned vessel
  VesselTrading.cs     # [TrackStation] — green toolbar, transfer vessel to another player;
                       #   stamps transferTarget field, merger reassigns playerID on next merge
  KerbalRestrictor.cs  # [SpaceCentre] — warns against stock Kerbals in Astronaut Complex
  StarterKerbals.cs    # [SpaceCentre] — generates 4 random Kerbals for new players (0 owned)
  OrbitColors.cs       # [Flight+TrackStation] — colors orbit lines + icons by player;
                       #   VesselColorCache + VesselOwnerCache populated at save load
  Relations.cs         # Enum: Friendly / Neutral / Hostile
  AgencyCommNet.cs     # [Flight] — zeros antennaRelay.power for Neutral/Hostile vessels every 6s
  GitHubClient.cs      # UnityWebRequest GitHub Contents API (GetSha, DownloadFile, PutFile)
  SaveSyncUI.cs        # [SpaceCentre] — blue toolbar: submit save, open relations dialog, settings
  LaunchSites.cs       # LaunchSiteRegistry (pad ownership, runtime site discovery)
                       #   + LaunchSiteFees: charges for using another agency's pad
  MiniJson.cs          # dependency-free JSON reader/writer; no KSP/Unity refs
  LiveSessionClient.cs # relay TCP client on a background thread; no Unity calls
  LiveSessionUI.cs     # [EveryScene] — presence, peer telemetry, drift, chat
  AssemblyInfo.cs
  KSPClubPlugin.csproj

plugin/GameData/KSPClubPlugin/
  KSPClubPlugin.dll    # built output — copy to live KSP after dotnet build
  README.txt

docs/
  onboarding.md        # player setup guide (needs update: missing relations/colors/trading)
  game-master.md       # weekly merge runbook
  sfs-format.md        # .sfs grammar, VESSEL/ORBIT fields, scenario classification

tests/
  test_parser.py       # parser + serializer
  test_merge.py        # layers, time, vessels, kerbals, mods, builder
  test_subspace.py     # sync modes, projection, launch horizon, natural objects
  test_launchsites.py  # pad ownership, auditing, distribution into saves
  test_relay.py        # live relay over real sockets (no pytest-asyncio needed)
```

## Running Tests

```bash
/opt/homebrew/bin/python3.10 -m pytest tests/ -q
```

All should pass. A few real-save tests are `skipif` when the KSP CLUB install isn't present.

## Building the Plugin

```bash
cd plugin/KSPClubPlugin
dotnet build -c Release
# DLL auto-copied to plugin/GameData/KSPClubPlugin/KSPClubPlugin.dll
```

Then deploy to the live KSP install:
```bash
cp plugin/GameData/KSPClubPlugin/KSPClubPlugin.dll \
  ~/Library/Application\ Support/Steam/steamapps/common/KSP\ CLUB/\
  Kerbal\ Space\ Program\ CLUB/GameData/KSPClubPlugin/
```

Requires `dotnet` 7.0. KSP assemblies resolved from the default Mac Steam path automatically.

## Key Design Decisions

**Vessel ownership** — primary: `KSPClubScenario.OWNED_VESSELS` persistentId list (saved in the .sfs). Fallback: `playerID` field stamped on VESSEL nodes via `onProtoVesselSave`. Secondary fallback: `claim_untagged=True` claims untagged vessels for the submitter.

**Kerbal ownership** — same pattern: `OWNED_KERBALS` name list in the scenario, then `playerID` field stamped in KERBAL nodes via post-save file processing (`StampKerbalsInFile` uses `ConfigNode.Load/Save`).

**Vessel stamping** — vessels are stamped in `onProtoVesselSave` (fires per-vessel during serialisation — the correct hook). Kerbals are stamped by reading/writing the .sfs file directly after save, since no per-Kerbal save event exists.

**Vessel transfer** — plugin stamps `transferTarget = kent` on a vessel. Merger detects it in `layers.py`, reassigns `playerID` to the target, clears the field. Vessel routes to target's save after next merge.

**Orbit colors** — player picks a named color (`blue/red/green/etc`). Color stamped as `playerColor = R,G,B` on vessel nodes via `onProtoVesselSave`. At load time, `ClaimExistingFromNode` populates `OrbitColorsBase.VesselColorCache` (persistentId→Color) and `VesselOwnerCache` (persistentId→playerId). `OrbitColors` applies colors when map view opens; modulated by relation (Friendly=full, Neutral=dimmed, Hostile=dim red).

**CommNet** — `AgencyCommNet` caches original `antennaRelay.power` for non-owned vessels. For Neutral/Hostile vessels, zeros the relay power so they can't act as relay hops. Runs every 6s in flight. Each player's game is independent so this is per-player.

**Relations** — `Friendly / Neutral / Hostile` per player. Stored in `player.cfg` under `RELATIONS {}` block. Used by OrbitColors (brightness), AgencyCommNet (relay access), and VesselProtection (future: visibility).

**Launch facilities** — each agency gets a home site in `players.json`
(`launchSite`). The merger writes the whole pad map into every rebuilt save's
`KSPClubScenario` as a `LAUNCH_SITES` block, so each player's game knows who
owns what without a second sync channel. Launching from another agency's pad is
*charged, not blocked*: the plugin records a `kind=launch` transaction and the
merger settles it like a fuel sale. Latitude is the real mechanic — an
equatorial pad is cheap to equatorial orbit, a northern one cheap to polar — so
agencies specialise without a rule saying they must. Sites are discovered at
runtime from `PSystemSetup.Instance.LaunchSites`, so Making History and Kerbal
Konstructs pads work unchanged.

**Live sessions** — on-rails state only (orbits, situations, altitudes), never
in-bubble physics and never spawning peer craft into a save. The relay is
disposable: it writes nothing the merge depends on, so losing it costs a session
rather than a career. Plain TCP with newline-delimited JSON rather than
WebSockets, because KSP's Mono runtime is unreliable about those.

**Scenario classification** — `PERSISTENT_SCENARIOS` includes career progression, building levels, strategies, waypoints, sentinel targets, contract events, and `KSPClubScenario`. `DYNAMIC_SCENARIOS` is world state only (asteroids, CommNet, ROCs, resources, destructibles). Unknown scenarios default to persistent.

**Stock Kerbals** — Jeb/Val/Bill/Bob stripped from all merged saves. New players get 4 random Kerbals auto-generated by `StarterKerbals` on first Space Center entry.

## Saves Repo Layout

```
ksp-club-saves/
  submissions/<id>/persistent.sfs   ← player uploads (in-game toolbar or GitHub Desktop)
  output/<id>/persistent.sfs        ← rebuilt save after merge (auto-downloaded by plugin)
  output/<id>/news.json             ← that player's own news feed (see below)
  universal/persistent.sfs          ← canonical world state
  news/latest.json                  ← PUBLIC events only (safe for Discord)
  config/
    players.json    ← {id, displayName, agencyName}
    modlist.txt     ← allowed part names (empty = disabled)
    intel.json      ← fog-of-war tunables (optional; defaults are the spec)
  intel/<id>.json   ← that player's contact catalogue (merger-owned)
  .github/workflows/merge.yml       ← auto-merge on all-submitted push or Sunday 23:00 UTC
```

## Weekly Workflow

**Automated** — GitHub Actions runs the merge when all players have submitted, or on Sunday 23:00 UTC. Players submit via in-game toolbar button and receive the merged save via main-menu auto-download prompt.

**Manual** (game master):
```bash
cd ~/ksp-club
ksp-club status      # who has submitted
ksp-club validate    # check saves
ksp-club subspaces   # where everyone's clock is
ksp-club sites       # who owns which launch pad
ksp-club merge       # pull → merge → push output
ksp-club intel       # what each player knows about everybody else
ksp-club leaks       # what each output gives away about everybody else
```

Setting up a live session:

```bash
ksp-club rendezvous wade kent   # put them on one clock at the next merge
ksp-club rendezvous --clear     # send everyone back to their own subspace
python3 live/relay.py --key <word>
```

See `live/README.md`.

## Per-recipient news and the disclosure audit

The news feed used to go out identically to everyone, which announced every
launch, orbit and landing to the whole club — exactly what a detection sensor
is meant to earn. `merger/merge/news.py` now tags each event:

- **`public`** — Hall of Fame firsts, Kerbal hires and deaths. Everyone hears
  these. A first claimed in silence is no fun, and who you hired says nothing
  about where your hardware is.
- **`observable`** — launches, orbit changes, landings, dockings. These carry a
  `subject` (the player they expose) and a `vesselId`.

`merger/merge/visibility.py` decides who hears an observable event. **The owner
decides**: if X has declared Friendly toward P, P hears about X's programme.
That is one-way on purpose — declaring friendship is an act of disclosure, not
a demand for it, which is what gives a player a reason to ask for reciprocity.
Full *vessel* truth still needs mutual friendship.

Relations are declared in the plugin's Relations dialog, stored in
`player.cfg`, and echoed into each save's `KSPClubScenario` as
`DECLARED_RELATIONS` so the merger can read them. The merger never writes them
back; `player.cfg` is the source of truth.

`ksp-club leaks` reads the distributed output back off disk and reports, for
every name in it, whether the recipient is entitled to know it. This is the
only honest test of fog of war, because fog of war is enforced by what the
merger writes, not by the plugin or by good manners. Today it reports a large
number — that is the Phase 1 scoreboard, not a bug. `--strict` exits 1 and is
meant for CI once Phase 1 lands.

See `docs/intel-update-plan.md` for the whole build plan and
`docs/intel-and-sensors.md` for why it is shaped that way.

## Fog of war (Phase 1)

Off by default. Turn it on with `{"fogOfWar": true}` in
`ksp-club-saves/config/intel.json`; turning it off restores the old behaviour
exactly, so a club can try a season and change its mind.

Each player has a **catalogue** (`intel/<id>.json`, merger-owned) of
**contacts**: one rival vessel as that player understands it. Two numbers do
the work — `tier` (how much is known) and `observedUT` (when it was known).

| Tier | Written into the save |
|---|---|
| 1 Detected | A `KSPClub.Contact{S,M,L,XL}` placeholder: orbit and size, named "Contact N". No owner, no agency, no parts. |
| 2 Identified | The real craft and name, crew stripped and every resource zeroed. |
| 3 Inspected | The truth. |
| none | Absent from the save entirely. |

The orbit written is the one from `observedUT`, not the current one. That
single field is the whole mechanic: KSP flies the stale elements forward on
its own, so a target that coasted is exactly where you think it is and one
that burned is not. No propagation code was needed.

Supporting rules, each of which exists because leaving it out broke something:

- Contacts observed *after* a player's subspace UT are not shown. Otherwise
  subspace time and observation age stack, and a player sees a contact
  observed in their own future.
- The tracking-station sweep runs against each player's own projected vessel
  list, not the canonical-UT universe, for the same reason.
- A rival's crew is only in your roster if you can see them aboard something
  (`crew_aboard`). A roster listing every Kerbal in the club says how big each
  programme is and who is flying this week.
- `extract` skips any vessel carrying `KSPCLUB_INTEL`. Ghosts come back in
  next week's submission looking like ordinary craft, and claiming one would
  hand the observer a free copy of what they were watching.

The free floor is the KSC tracking station (`merger/intel/baseline.py`):
level 1 sees low Kerbin orbit, level 2 all of it, level 3 adds the Mun and
Minmus and identifies what is close. It cannot see the ground — a ground radar
is horizon limited, which is exactly why a rival's surface base stays secret
until somebody flies a camera over it.

`ksp-club intel [player]` prints the catalogues. `ksp-club leaks` is the
tripwire: with fog on it reports **no leaks** on the current saves, with it off
it reports 59. It checks vessel nodes, the Kerbal roster, flag plaques,
`KSPClubScenario`, `ContractSystem` and the news feeds; for an earned contact
it verifies the node really honours the tier it claims.

Names the recipient is entitled to are masked out of the text before the
hunt. Without that, Ed's own Kerbal — renamed "Kent Kerman (ed)" to break a
collision with Kent's — matches Kent's secret as a substring and reports a
leak that is not there. It only shows from the *second* merge, because the
renamed form reaches the audit after one round trip through a submission.
Masking rather than dropping the token keeps the tripwire: Kent can own a
"Hermes" while Ed owns a "Hermes II", and a real mention still lands.

Two further defences, both independent of `fogOfWar`:

- **The ownership ledger.** `extract` reads `persistentId → owner` from the
  previous universal state and refuses any vessel the ledger gave to somebody
  else, whatever the submission says. A contact with its `KSPCLUB_INTEL` stamp
  deleted and `playerID` rewritten becomes an orphan warning, not a free
  spacecraft. New launches are not in the ledger and pass normally.
- **Ownership lists are pruned.** `OWNED_VESSELS` and `OWNED_KERBALS` are cut
  down to what the rebuilt save actually contains. The plugin claims on sight
  and never un-claims, so they accumulate rival names.

Angular comparisons must go through `subspace.angle_difference`. Stored mean
anomaly is left unwrapped (KSP copes, and 164 of 174 current orbits are
outside -pi..pi); wrapping happens at the point of comparison only.

## Manoeuvre detection (Phase 2)

Also behind `fogOfWar`. When a contact is re-observed, the merger propagates
the *stored* elements to the new UT and compares them with what it just saw.
A mismatch means the target did something between the two observations, and
the observer is told only that — never what, never exactly when. Events land
in the contact's history and in that player's news with the window
`[UT_old, UT_new]`.

`merger/intel/bodies.py` + `merger/data/bodies.json` are the stock system.
`tools/gen_bodies.py` regenerates the data file from irreducible primitives
(mu, radius, atmosphere, parent, the body's own orbit) and **derives** each
SOI as `a * (mu/mu_parent)**0.4`. The published SOI radii in that script are
a check, not an input: the generator refuses to write if its own arithmetic
disagrees by more than 0.1%. Nothing is hardcoded anywhere else.

`merger/intel/propagate.py` is patched conics. Always solve Kepler from the
orbit's own epoch in one step — never integrate, never step. SOI escape is
analytic (`r = SOI` -> true anomaly -> time); SOI capture needs a search, so
it adaptively steps with a bound derived from a provable closing-speed cap and
then bisects. Gotchas that cost real time:

- A Mun arrival is **retrograde-equatorial in the Mun frame** (inc = pi).
  `atan2(ey, ex)` puts it on the wrong side of the orbit — 4,845 km of error
  at the boundary, which would have made every Mun arrival look like a burn.
  Use `atan2(-ey, ex)` when `hz < 0`, and the matching sign in the circular
  branch.
- Newton on Kepler's equation does not converge at e=0.99, M=-2.0. Bracket it
  (`|E - M| <= e`) and fall back to bisection.
- After an escape the search would immediately re-capture at the same instant.
  `_EVENT_EPSILON` plus a `just_left` rule stops the chatter.

`merger/intel/manoeuvre.py` compares elements, not positions. The plan said to
*skip* LAN below 0.5 deg inclination and AOP below 0.005 eccentricity. Doing
that throws away real signal, because those angles are undefined individually
but their **sums are not**:

| Orbit | Compared |
|---|---|
| inclined + elliptical | LAN, AOP, MNA |
| inclined, circular | LAN, and ARGLAT = AOP+MNA |
| equatorial, elliptical | LPE = LAN+AOP, and MNA |
| equatorial + circular | LONGITUDE = LAN+AOP+MNA |

Without this a circular equatorial orbit reports 1.25e-6 m/s "burns" forever.

A periapsis below the atmosphere reports `decaying`, not `burned`, and only
on a body that *has* an atmosphere — below an airless surface is an impact.
Identity events are `docked`, `split` and `lost`; landed, recovered and
destroyed all report as a plain `lost`, so the observer never learns which.
A split mints a new tier 1 contact.

### The tolerance table is a noise floor, not the sensitivity

Element tolerances say the numbers moved further than arithmetic explains.
They cannot say a human caused it: a Kerbal stepping outside, a fairing
coming off and a vessel settling into physics range all move the numbers too.
So anything past the floor is *priced* by `merger/intel/deltav.py`, and only a
burn worth at least `minReportedDvMs` (`config/intel.json`, default 0.5 m/s)
is reported. Measured end to end, the smallest burn that produces a news item
is exactly 0.5 m/s at every gap from an hour to a month, and the recorded Δv
matches the burn applied to four decimals.

The floor still earns its place: it keeps a 33 ms fit off the thousands of
contacts that coasted, which cost 0.02 ms each.

`deltav.estimate` works on orbit *shape* — the angular momentum vector
`h = r × v` and the eccentricity vector `e = (v × h)/mu − r̂`. Both are
constants of a two-body orbit, so they need no epoch, no anomaly and no angle
unwrapping, and they behave perfectly at zero eccentricity, zero inclination
and inclination π. For an impulse `d` at position `r`:

    dh = r × d                                       (exact, linear)
    de = [ v × (r × d) + d × h + d × (r × d) ] / mu  (one quadratic term)

so each candidate burn point is a 6×3 least-squares fit and Gauss-Newton
absorbs the quadratic term. The burn point is unknown, so it is scanned; at
the true one the residual falls to zero. Two orbits generally meet twice and
both explain the observation, so the search takes every local minimum of the
residual and reports the *cheapest* of the ones that fit.

Scanning uses 4 Gauss-Newton passes and refinement uses 32. That split is
deliberate: ranking burn points converges fast, but a 1000 m/s burn needs ~30
passes to converge, and paying for those 360 times over made it 1.1% wrong
*and* slow.

**Known limit**, and it is correct rather than missing: a phasing manoeuvre
that perfectly restores the original orbit is invisible, because the minimum
Δv explaining a pure phase offset really is ~0 — an arbitrarily small period
change, left running for a week, produces any offset you like.

A reference-body change is the one finding reported with no Δv. Being
somewhere the propagated path does not reach is unambiguous by itself.

### News versus catalogue

The feed says only *"TRACK LOST: Contact 7 is not where it should be. It
manoeuvred some time in the last 7.0d."* Which elements moved and how big the
burn was go to the catalogue history. A feed that recites "changed SMA, ECC,
LPE, MNA; at least 29.95 m/s" hands every observer a free flight analysis they
did not earn and buries the one thing that is news.

**The tolerances and the Δv floor are provisional** until recorded save pairs
replace the synthetic fixtures — in particular a physics load-in with no burn,
an EVA and re-board, a small-part decouple and a 0.1 m/s RCS nudge, which are
the four things the floor has to sit above.

## Plugin Config (`player.cfg`)

Stored at `GameData/KSPClubPlugin/PluginData/player.cfg`. Fields:
- `playerId`, `agencyName`, `colorName` — identity
- `githubToken`, `repoOwner`, `repoName`, `saveName` — sync config
- `lastOutputSha` — SHA of last downloaded output save (prevents re-prompting)
- `RELATIONS {}` block — per-player Friendly/Neutral/Hostile stances
- `liveHost`, `livePort`, `liveKey` — live session relay (host is a Tailscale
  address when players are on different networks)

## Python Version Note

- `/Library/Developer/CommandLineTools/usr/bin/python3` — system Python 3.9, no pip access
- `/opt/homebrew/bin/python3.10` — use this for everything

CLI installed at `/opt/homebrew/bin/ksp-club`.
