# KSP CLUB intelligence update: build plan

*Dec 19, 2026 · @Wade*

## Overview

The intelligence update makes **staleness the mechanic**: every fact you hold
about a rival has an age, and sensors exist to make that fact newer or more
detailed. You are never denied information outright. You are given out-of-date
information, and closing the gap costs money, launches and orbital planning.

Players only ever log attempts. What they learn is decided by the merger
against the true universe and arrives with the next save.

## Design pillars

1. **Physically honest.** Intel decays because targets burn, not because of a
   tuned constant. A coasting station stays known for a season; a tug that
   lights its engine is lost the moment it does.
2. **Each sensor answers one question.** Radar answers "is something there", a
   telescope answers "what is it", a camera answers "what is it doing", ELINT
   answers "who is talking". No single part answers all of them, which is what
   makes decoys and counter-intel meaningful.
3. **Spy missions are orbital mechanics problems.** Polar targets need polar
   orbits, repeat coverage needs resonant ground tracks, good imagery needs
   lighting. No new rules, just KSP pointed at a target that matters.
4. **The merger holds the truth; your save holds only what you know.** Fog of
   war is enforced by what the merger writes into each player's save, never by
   hiding data the player can open.
5. **You take the picture now; the developed product arrives next merge.**
   In-game sensors aim and log. The merger checks each logged observation
   against the truth and returns the result.
6. **Watching costs the watcher, and sometimes the watched.** Emitting sensors
   are visible to ELINT, watch slots are limited, and every counter-intel
   option has a price.

### Explicitly out of scope

- **Technology theft that removes progress.** Replaced by dossiers that only
  help a player catch up (see [Tech dossiers](#tech-dossiers)).
- **A one-click "run every instrument" button.** It would flatten the tradeoff
  between passive and emitting sensors. Instruments are operated individually,
  and watch alerts handle automation for passive sensors only.
- **Live, simultaneous intel.** Everything resolves at merge time; in-session
  views show your save's copy of the world.

## Phase 0: foundation fixes

Two existing leaks defeat fog of war before any intel code exists, so they ship
first.

### 0.1 Repo secrecy

Every player can read the whole of `ksp-club-saves`, including other players'
`submissions/` and `universal/persistent.sfs`. GitHub has no per-folder read
permissions. Pick one option and record the decision in the saves repo README.

**Option A: encryption (recommended).**

- The merger owns an `age` keypair. Its public key is committed at
  `config/merger.pub`; the private key lives only as a GitHub Actions secret.
- Each player has an `age` keypair. The plugin generates it on first run and
  stores the private key in `GameData/KSPClub/PluginData/identity.key`. The
  public key is registered in `players.json`.
- The plugin encrypts submissions to the merger key:
  `submissions/<id>/persistent.sfs.age`.
- The merger decrypts in memory, merges, then encrypts each output to its
  owner: `output/<id>/persistent.sfs.age`.
- `universal/` is never committed. The merger keeps it as an encrypted artifact
  for its own continuity only (`state/universal.sfs.age`, merger key).
- Intel state (`intel/<id>.json`) is encrypted to the merger key. Players
  receive their own catalogue projected into their save and as
  `output/<id>/intel.json.age`.
- C#: use a small age-compatible library or a bundled `age` binary called via
  `Process`. Check this works on Windows, macOS and Linux before committing to
  it.

**Option B: honor system.** ← **chosen, Dec 2026.** The house rule is written
up in the saves repo README.

- No code changes. The README states that opening other players' folders is
  cheating.
- ~~Still remove `universal/` from the repo~~ — **not done, deliberately.**
  GitHub Actions runs the merge, and without a committed `universal/` it has
  no previous world state between runs: the news diff, the ownership ledger
  and world continuity all break. Removing it would also only be cosmetic,
  since `submissions/` holds the same truth and has to stay.

  **TODO.** The cheapest real improvement here is not encryption. Move
  `universal/` — and later `intel/` — into a second private repo that only
  the Actions deploy key can read, and have the merge check it out as a
  step. Players keep pulling `ksp-club-saves` for their own output and never
  see the full world state at all. That removes the easiest accidental
  spoiler, the one where somebody clicks the wrong folder in GitHub Desktop
  and learns where everybody is, without asking anybody to manage a keypair.
  It does nothing about `submissions/`, which is why it is a mitigation and
  not Option A.

### 0.2 Per-recipient news

**Built.** `merger/merge/visibility.py`, `ksp-club leaks`. One decision was
forced while implementing it and is worth recording: disclosure is **one-way**
and the *owner* grants it. If X declares Friendly toward P, P hears about X's
programme; P declaring Friendly toward X buys P nothing. Full vessel truth
still needs mutual friendship, as the diplomacy table says. Relations now ride
into the save as `DECLARED_RELATIONS`, because they previously lived only in
`player.cfg` where the merger could never see them.

The news feed currently announces launches, orbits and landings to everyone,
which gives away exactly what launch detection is meant to earn.

- Split news events into **public** (Kerbal hires and deaths, Hall of Fame
  firsts, propaganda broadcasts, diplomacy changes) and **observable**
  (launches, orbit changes, landings, dockings).
- Observable events reach a player only if they would know about it: they own
  the vessel, they are Friendly with the owner, or their catalogue gained a
  contact or event covering it this merge.
- Output becomes `output/<id>/news.json` per player. The Discord webhook posts
  only public events.
- Hall of Fame firsts stay public. Claiming the first Mun landing is a
  deliberate announcement, and it's fun.

### 0.3 Debris cleanup

**Built.** `debrisMaxAgeDays` in `config/intel.json`; the default of 21 KSP
days is unchanged, and 0 keeps debris forever.

The planned debris cleanup removes the clutter that "bury the signal" relies
on. Change it to remove debris only after N seasons (default 3, configurable in
`config/intel.json`).

## Contact catalogue and intel tiers

Each player has a **catalogue** of contacts. A contact is what that player
knows about one rival vessel: its orbit as of some UT, how detailed the
knowledge is, and where it came from. The merger owns all catalogues and writes
each player's save from their catalogue alone.

### Intel tiers

Tiers are cumulative. A higher tier includes everything below it.

| Tier | Name | Earned by | Player learns |
|---|---|---|---|
| 0 | Unknown | Nothing | Vessel is absent from your save |
| 1 | Detected | Radar, IR burn detection, ELINT fix, tracking station | Orbit elements and epoch; size class (S/M/L/XL from RCS); "Contact N" label |
| 2 | Identified | Telescope, SAR | Real vessel name, owner agency, vessel type, rough configuration |
| 3 | Inspected | Camera pass, inspector cubesat | Part list, crew count, resource levels, docked modules |

Owner agency shows at tier 2. At tier 1 the owner is "Unknown" unless an ELINT
fix attributed the transmitter.

**Free text.** Anything a player typed is tier 3, with one exception: the
vessel's name, which is tier 2 because naming a craft is how you identify it
and identification is what tier 2 is for. Everything else a player wrote —
flag plaques, the Kerbal recorded as having planted one, custom labels, and
whatever later features let people type into — needs a close look to read.

This is a default, not a list. Plaques leaked in Phase 1 precisely because
the tier rules enumerated *structural* things (crew, resources, parts) and a
plaque is none of those. A rule that covers text nobody has written yet is
cheaper than rediscovering the problem per feature.

### Projection rules (what the merger writes into your save)

- **Own vessels:** real node, as now.
- **Friendly agencies' vessels:** real node, current truth (see
  [Diplomacy integration](#diplomacy-integration)).
- **Tier 1 contact:** a placeholder vessel. One `KSPClub.Contact` part, real
  orbit elements as of `observedUT`, name "Contact 7", type `Unknown`, no crew,
  no resources. Its size class sets which placeholder model is used (S/M/L/XL),
  so a decoy can pass as a station.
- **Tier 2 contact:** the real part list and name, with crew removed and all
  resource amounts set to zero. Orbit as of `observedUT`.
- **Tier 3 contact:** the real node exactly as it was at `observedUT`,
  including crew and resources.
- **Surface vessels:** same tiers. A tier 1 surface contact is a placeholder at
  the last known lat/lon.

Every written contact carries
`KSPCLUB_INTEL { contactId, tier, observedUT, source }` in its vessel node so
the plugin can label it.

KSP propagates the stale orbit forward on its own. If the target coasted, the
projection is exactly right. If it burned, the ghost keeps flying the old orbit
until someone looks again, which is the intended fog.

### Stale contacts across SOI changes

A contact keeps the SOI it was observed in. If the real vessel has since left
for the Mun, your ghost stays in Kerbin orbit until a new observation. The
merger never moves a contact between SOIs on its own; that would leak the
truth.

### Placeholder part

`KSPClub.Contact` is a config-only part: a stock model (the small probe core)
with four `MODEL` scale variants for S/M/L/XL and a grey material. It is not in
the VAB (`TechHidden = true`, `category = none`). Vessel protection already
stops players flying it.

## Manoeuvre detection

When a fresh observation of a contact disagrees with the stale elements
propagated forward, the target burned. The merger reports **when** it could
have happened, not where it went. This is pure maths on data the merger already
holds, and it ships before any sensor part.

### Algorithm

For each contact with a new observation at `UT_new`:

1. Take the stored elements (epoch `UT_old`) and propagate to `UT_new` with
   patched conics, including SOI transitions.
2. Compare predicted and observed **elements**, not positions: a small anomaly
   error swings position by kilometres and would false-alarm constantly.
3. If any tolerance below is exceeded, the numbers moved further than
   arithmetic explains. That is a **trigger**, not a finding.
4. Price it: estimate the smallest single impulse that turns the predicted
   orbit into the observed one (`merger/intel/deltav.py`). Report a manoeuvre
   only when that estimate reaches `minReportedDvMs`.
5. Emit `contact_burned { contactId, window: [UT_old, UT_new] }` to that
   player's news, and the element list and Δv estimate to the catalogue
   history. The news says only that it moved; the detail is a product the
   player goes and reads.
6. If the merger has the owner's burn log (see
   [Observation logging](#observation-logging-and-verification)) and the
   observer had IR coverage at a logged burn, narrow the window to that burn's
   UT.

### Tolerances: a noise floor, not the sensitivity

The table below is **not** what a player can detect. It is the floor beneath
which the merger does not bother asking the question — a cheap test that keeps
the Δv fit off the thousands of contacts that simply coasted. Its sensitivity
is a function of the observation gap, not a constant, because mean anomaly
integrates period error: at 800 km it bottoms out near 0.04 m/s an hour later
and 0.002 m/s a month later.

**The reported sensitivity is `minReportedDvMs`** (`config/intel.json`,
default 0.5 m/s). Measured end to end, the smallest burn that produces a news
item is exactly that figure at every gap from one hour to one month, and the
Δv the catalogue records matches the burn applied to four decimal places.

| Element | Threshold |
|---|---|
| SMA | relative change > 0.2% |
| ECC | absolute change > 0.002 |
| INC | > 0.05° |
| LAN | > 0.1° |
| AOP | > 0.2° |
| Mean anomaly at epoch | > 1° after propagation |
| Reference body | any change not explained by the propagated SOI path |

LAN and AOP are ill-defined for near-equatorial and near-circular orbits. The
plan originally said to skip them there; **do not** — skipping throws away the
only signal those orbits have. Compare the well-defined sums instead:

| Orbit | Compared |
|---|---|
| inclined + elliptical | LAN, AOP, MNA |
| inclined, circular | LAN, and ARGLAT = AOP + MNA |
| equatorial, elliptical | LPE = LAN + AOP, and MNA |
| equatorial + circular | LONGITUDE = LAN + AOP + MNA |

A reference-body change is the one finding reported without a Δv estimate.
Being somewhere the propagated path does not reach is unambiguous on its own.

**Known limit.** The Δv estimate compares orbit *shape* — the angular momentum
and eccentricity vectors, which are free of epoch and of every degenerate-angle
problem. It is therefore blind to a phasing manoeuvre that perfectly restores
the original orbit. That is not an oversight: the minimum Δv explaining a pure
phase offset really is ~0, because an arbitrarily small period change left
running for a week produces any offset you like.

### Identity events

These are reported separately from burns, because they are different intel:

- **Docked:** the contact's `persistentId` disappears and its parts appear
  inside another vessel's node. Report "Contact 7 docked with Contact 3" if the
  observer holds both; otherwise "Contact 7 lost".
- **Split:** a new vessel appears whose parts came from a known contact
  (undocking or staging). Report "Contact 7 split" and create a new tier 1
  contact for the piece.
- **Landed / recovered / destroyed:** the vessel no longer exists in truth.
  Report "Contact lost" only. The observer never learns which.

### False positives to handle

- **Coming off rails:** small physics perturbations when a vessel loads.
  Covered by `minReportedDvMs`, not by the tolerances — a load-in nudge trips
  the element floor easily and then prices out at centimetres per second.
- **Kerbals and small parts leaving:** an EVA, a re-board, a decoupler. Same
  mechanism: real, tiny, and priced below the floor.
- **Atmospheric drag** on low orbits around Kerbin, Eve, Duna, Laythe:
  periapsis inside the atmosphere decays without a burn. Skip SMA/ECC checks
  when periapsis is below the atmosphere top, and report "orbit decaying"
  instead.
- **Precision drift** in the merger's own Kepler propagation over very long
  gaps. Propagate in double precision and from the original epoch, never
  step-wise.

## Sensor system

All sensors share one PartModule, `ModuleClubSensor`, so every sensor part is a
`.cfg` with different numbers. The same stats are read by the merger, which
does the authoritative detection maths.

### ModuleClubSensor fields

```
MODULE
{
    name = ModuleClubSensor
    sensorType = radar        // radar | optical | camera | sar | ir | elint | inspector
    emitting = true           // true = visible to rival ELINT while powered
    maxRange = 2500000        // m
    fovDeg = 360              // full cone angle; 360 = omnidirectional
    refRCS = 10               // m^2; target size detectable at maxRange (radar, sar)
    apertureM = 0.6           // m; optical diffraction limit (optical, camera, ir)
    wavelengthM = 5.5e-7      // m
    pixelPitchUm = 10         // camera/ir detector pitch
    focalLengthM = 3.0
    swathKm = 30              // camera, sar
    altitudeCeilingM = 400000 // camera, sar; above this, no product
    needsSunlit = true        // optical, camera
    minPhaseDeg = 0
    maxPhaseDeg = 120         // target sun-phase limit (optical)
    burnThresholdkN = 50      // ir: smallest burn detected at maxRange
    ecPerSec = 2.5
    storageFrames = 0         // > 0 means it needs film or a recorder
}
```

In game the module handles power draw, the on/off toggle, the emitting flag,
and logging observations. It never decides what was learned.

### Single source of truth for stats

The merger only sees part names in saves. A build step parses
`GameData/KSPClub/Parts/**/*.cfg` and writes `merger/data/sensors.json` (part
name to module fields). CI fails if the cfgs and JSON disagree. Never hand-edit
the JSON.

### Detection rules (evaluated by the merger)

For an observer sensor S, a target T and a time t, all must hold: S powered and
EC available at t (from the observation log), line of sight not blocked by a
body, range within the rule below, and T inside S's FOV.

| Sensor | Range rule | Extra conditions | Max tier |
|---|---|---|---|
| Radar | `range ≤ maxRange × (RCS_T / refRCS)^(1/4)` | none | 1 |
| Optical | resolve if diffraction size `1.22 λ/D × range < 0.5 × target length`; otherwise unresolved | target sunlit, phase within limits | 2 (1 if unresolved) |
| Camera | altitude ≤ ceiling and target inside swath | target sunlit; frame stored | 3 |
| SAR | altitude ≤ ceiling, target inside swath | none (works in darkness) | 2 (3 with multi-look ≥ 4 on the same pass) |
| IR | `range ≤ maxRange × sqrt(thrust_kN / burnThresholdkN)` | a logged burn in progress at t | 1 (event + rough position) |
| ELINT | `range ≤ maxRange` | target transmitting (antenna on, EMCON off) | 1 bearing; a fix needs two bearings |
| Inspector | `range ≤ maxRange` (short, ~2 km) | target sunlit | 3 |

The radar rule is the radar range equation's fourth-root law: doubling range
needs 16× the cross-section.

### Radar cross-section

**Revised.** The original design had the plugin compute a vessel's radar
cross-section and write `KSPCLUB_RCS` into the save, with the merger
sanity-checking it against part count. That is the wrong shape: RCS sets
detection range directly, the submission is a text file on somebody else's
computer, and a sanity check catches a lazy edit but not a careful one. It is
the same mistake the ownership ledger was built to fix.

Instead:

- A dev tool measures each part's projected area **once**, in KSP, and writes
  `merger/data/rcs.json` — part name to square metres. It is committed, so it
  is reviewable, and it is the merger's number rather than the submission's.
- The merger sums RCS from the part names in the vessel node, which it can
  already read, applying radar-absorbent panels (× 0.3 on the parts they
  cover) and reflectors (`rcsBonus`) from the same file.
- A part missing from `rcs.json` falls back to a conservative default and
  raises a merge warning naming it, so new parts surface rather than silently
  becoming invisible.
- `KSPCLUB_RCS` in a submission is **ignored**. The plugin may still write it
  for its own in-flight display.

### Tracking station baseline

Every player gets a free ground radar at KSC whose range scales with tracking
station level:

| Tracking station level | Coverage |
|---|---|
| 1 | Kerbin SOI below 250 km altitude, tier 1 |
| 2 | All of Kerbin SOI, tier 1 |
| 3 | Kerbin SOI including the Mun and Minmus, tier 1; Kerbin low orbit up to tier 2 |

Coverage is evaluated once per merge at the canonical UT, so the baseline sees
snapshots, not passes.

## Parts

Every part either answers a question no other part answers, or counters a
specific sensor. Wave 1 is config-only on stock models so the mechanics can be
played before any art exists.

### Wave 1: the complete loop (config-only)

| Part | Stock model to reuse | Key stats | Role |
|---|---|---|---|
| Radar dish (small) | Communotron 88-88 | maxRange 2,500 km, refRCS 10 m², emitting, 2.5 EC/s | Detection |
| Optical telescope | M700 Survey Scanner | aperture 0.6 m, max phase 120°, 1 EC/s | Identification, light curves |
| Nadir recon camera | Narrow-Band Scanner | ceiling 400 km, swath 30 km, 12 frames, needs sunlight | Inspection of surface and low-orbit targets |
| Film return canister | Mk1 heat shield + small hardpoint | 24 frames, heat-shielded | Images unlock on recovery |
| Inflatable decoy / radar reflector | Mk2-R radial parachute (deploy animation) | rcsBonus 200 m², 0.05 t | Fools radar |
| EMCON toggle | ModuleManager patch, not a part | Adds "Emissions off" to every antenna and radar | Run silent |

The EMCON patch adds `ModuleClubEmcon` to every part with
`ModuleDataTransmitter` or `ModuleClubSensor` where `emitting = true`. Off
means no CommNet link and no ELINT signature.

### Wave 2: needs observation logging

| Part | Key stats | Role |
|---|---|---|
| IR launch-warning sensor | maxRange 5,000 km, burnThresholdkN 50, wide FOV | Detects burns with UT |
| ELINT antenna | maxRange 10,000 km, passive | Bearings to transmitters; two bearings make a fix |
| Jammer | radius 200 km, strongly emitting | Blocks radar and ELINT near it; is itself the loudest ELINT source in the sky |
| Data recorder + secure downlink | capacity in frames, needs own-relay path to KSC | Alternative to film; makes your relays a target |

### Wave 3: depth

| Part | Key stats | Role |
|---|---|---|
| Side-looking radar (SAR) | ceiling 600 km, swath 50 km, looks 1–16, emitting | Imaging in darkness |
| Inspector cubesat | ~2 km range, 150 m/s Δv, detachable | Close orbital inspection |
| Deployable ground radar | Breaking Ground-style deployable, local SOI coverage | Owning awareness around a body |
| Radar-absorbent panels | RCS × 0.3 on covered parts, +40% mass of covered parts | Stealth that costs Δv |
| Chaff / debris dispenser | 6 charges, each spawns a debris contact | Buries the signal on purpose |
| Camo netting (surface) | Caps surface vessel at tier 2 for camera passes, heavy | Counters site surveys |

### Wave 4: art

Custom meshes for the hero parts only: recon camera, large telescope, SAR
antenna, inspector cubesat. Made in Blender with KSP PartTools in Unity 2019.4
(match KSP's exact version).

### Power and lighting

Sensors draw serious EC. Cameras only work in sunlight, and a spy sat designed
with too little battery goes dark on the night side. Interactions between
power, lighting and orbit are a design constraint for the player, not something
to smooth over.

## Observation logging and verification

A save is a snapshot at submission time; it doesn't record what happened
mid-week. So the plugin logs events as they happen, and the merger verifies
each one against the truth before granting intel. The plugin is trusted to
report honestly that it *tried*; the merger decides what was *learned*.

### What the plugin logs

Stored in `KSPClubScenario` under `INTEL_LOG`, cleared after each successful
merge.

| Event | When | Fields |
|---|---|---|
| `OBS` | A sensor fires at a target (manual shot, or a watch auto-task) | UT, observer vessel pid, sensor part name + flightID, target contactId (never the true pid), observer orbit elements at UT, EC state, frames left |
| `BURN` | Any own engine burn longer than 2 s | UT start, UT end, vessel pid, position, total thrust kN, Δv |
| `EMIT` | A radar, jammer or antenna turns on or off, or EMCON toggles | UT, vessel pid, part, on/off |
| `RECOVER` | A film canister is recovered | UT, canister flightID, frames |
| `WATCH` | A watch is added or removed | UT, target contact id |

The plugin records *your own* burns and emissions. The merger uses them to
decide what rivals could have seen. Nobody logs anything about other players.

### What the merger does with an OBS

1. Look up the true target vessel at the logged UT: propagate its true elements
   from the nearest known state. If the owner's `BURN` log shows a burn between
   that state and the UT, propagate piecewise across the burn using the
   post-burn elements.
2. Propagate the observer from its logged elements (also trusted, but
   cross-checked against the observer's own submission and its own burn log).
3. Evaluate the detection rule for that sensor ([Sensor system](#sensor-system)).
4. On success, update the observer's catalogue: new elements and epoch, tier
   raised (never lowered), source recorded.
5. Create the developed product ([Imagery pipeline](#imagery-pipeline)) and a
   news item for the observer.
6. On failure, drop it silently. The player learns nothing, which is the same
   as the real world.

### Passive coverage (no OBS needed)

Radar, IR and ELINT also scan continuously while powered. For each powered
sensor the merger samples the week at fixed steps (default 10 minutes of game
time) between the previous canonical UT and the new one, using logged `EMIT`
and `BURN` events to know what was on and what was burning. This is the
expensive part of the merge. Cap it with a coarse pre-check: skip
target-sensor pairs whose orbits can never come within `maxRange`.

### Cheating

A modified plugin could fake observations. The merger's checks reject anything
geometrically impossible, which covers almost everything worth faking. Beyond
that, this is a friends club: the rule is written down, and the merger logs
every grant so a suspicious result can be inspected.

## Imagery pipeline

There are two kinds of picture. The **live view** in flight shows your save's
copy of the world and is for aiming, timing and counter-intel. The **developed
product** arrives after the merge and is rendered by your plugin from the true
data the merger sent back. Only the product counts as intel.

### Developed products

The merger writes `PRODUCT` nodes into `KSPClubScenario` of the observer's
output save:

```
PRODUCT
{
    id = p-2026w51-0007
    sensor = camera
    observedUT = 18403221.4
    contactId = c-0019
    geometry { range = 182000  phaseDeg = 41  sunElevDeg = 33  relVel = 2140  lookAzDeg = 0 }
    quality { pixelsAcross = 46  snr = 18  looks = 1 }
    VESSEL { ... }   // the true vessel node at observedUT, tier-stripped
}
```

The merger computes geometry and quality numbers; it renders nothing (it's
Python with no KSP). The plugin renders on first view and caches the PNG in
`GameData/KSPClub/PluginData/products/`.

If a product came from a camera with film, it stays locked until a `RECOVER`
event for that canister is merged, or until the frames reach KSC through a
downlink path of your own relays.

### Rendering method

1. Spawn the product's `VESSEL` into an off-screen layer, the same way KSP
   renders craft thumbnails.
2. Place a render-texture camera at the logged geometry (range, look angle, sun
   direction from `observedUT`).
3. Render with the sensor's shader (below).
4. Degrade: downsample to `pixelsAcross` pixels across the target, then upscale
   with nearest-neighbour. Resolution that changes with distance is the most
   convincing realism cue.
5. Add noise and artefacts for the sensor. Stamp a caption bar: sensor, UT,
   range, contact id.

### Per-sensor look

| Sensor | Shader | Degradation and artefacts |
|---|---|---|
| Optical telescope | Standard lit render | Gaussian PSF blur, shot noise scaled by 1/sunlight, motion blur from relVel × exposure, star field behind; unresolved targets drawn as a point |
| Recon camera | Standard lit render, nadir | Ground sample distance sets pixels; film grain; vignetting; terrain context visible around a surface target |
| IR | Replacement shader: part temperature to brightness via MaterialPropertyBlock (`skinTemperature`), white-hot or black-hot palette | Low resolution (longer wavelength), fixed-pattern noise, a few dead pixels, blooming on hot spots; engines, radiators and sunlit faces bright; space near black |
| SAR | Depth + normals pass, then re-binned into slant range × along-track coordinates | Backscatter = facing angle to sensor, strong returns from right-angle part joints; layover (tall things lean toward the sensor), radar shadow, foreshortening; multiplicative speckle averaged by looks |
| Inspector | Standard lit render, close range | Light compression artefacts; resource levels and crew readout overlaid as a data panel |

### Non-image products

- **Light curve** (telescope, unresolved target): brightness against time over
  the observation window, computed by the plugin by rendering the target at
  intervals. A steady curve means attitude-controlled; a periodic one means
  tumbling, which separates debris and decoys from live stations.
- **Radar return:** contact entry with orbit and size class. No image.
- **IR burn detection:** UT window, rough position, thrust class (small /
  medium / large).
- **ELINT bearing:** a line of bearing from the observer's position at UT; two
  non-parallel bearings within 1 hour of each other produce a fix (tier 1
  contact).

### Live views

Live views use the same shaders on a live render-texture camera attached to the
sensor part, showing your save's copy of targets. They exist to aim the shot.
Ship products first; live views can follow in a later release without changing
the data model.

## Intel Center UI

One toolbar app, **Intel Center**, available at the Space Center, in the
Tracking Station and in flight. Individual sensors get their own small windows
from the part's right-click menu.

### Intel Center tabs

1. **Catalogue.** A list of contacts: label or name, owner (or Unknown), tier
   icon, age since `observedUT` ("9d"), body, last event. Sort by age, tier or
   owner. Filter by body or owner. In flight, a "In range now" filter shows
   contacts inside any powered sensor's coverage.
2. **Contact card.** Opens from the catalogue. Gallery of products across
   merges, so a rival base can be scrolled week by week (pattern of life).
   Element history, event timeline (burned, docked, split, lost). Buttons:
   Watch, Target (sets KSP target), Focus in map.
3. **Alerts.** Predictive alerts for this session, plus change alerts from the
   last merge ([Watch alerts](#watch-alerts)).
4. **Products.** All developed products, newest first, including locked film
   frames waiting for recovery.
5. **Exposure.** What rivals may know about you: your vessels currently
   emitting, recent burns inside known rival IR coverage, and the overflight
   countdown for each of your sites. Counter-intel lives here.

### Per-part windows

| Part | Live window | Controls |
|---|---|---|
| Radar dish | Sweep display with blips sized by RCS; range and range-rate readout | Power, range scale |
| Optical telescope | Zoomed view, target crosshair, brightness readout | Target select, exposure, zoom, Take image |
| Recon camera | Nadir view with swath outline; next pass over the selected target | Arm for pass, frames remaining |
| SAR | Strip map that fills as you fly | Looks slider, look direction (left/right), Arm for pass |
| IR sensor | Thermal view | Palette (white-hot/black-hot), gain |
| ELINT antenna | Spectrogram waterfall, bearing list | Sensitivity |
| Inspector cubesat | Chase camera | Undock, approach, Take image |
| Jammer | Strength + "you are visible on ELINT" warning | Power, sector |
| Decoy | Deploy status | Inflate |
| Film canister | Frames stored, sealed status | Seal |

Every emitting control shows a warning the first time it's switched on each
session: *"This makes [vessel] visible to rival ELINT."*

### Map view overlays

- Stale orbits drawn dashed, fading with age. Under a day: solid; over 30 days:
  faint.
- Burned contacts get a red ring on the ghost and a "Lost track" label.
- ELINT bearings as thin lines from the observer position, for the last merge
  only.
- Rival recon ground tracks (contacts identified as recon sats) projected over
  your surface sites, with a countdown to the next overflight.
- Your sensor coverage: optional cones and swaths for your powered sensors.

Use ClickThroughBlocker windows and ToolbarController for the app button,
matching the existing plugin UI.

## Watch alerts

Any contact in the catalogue can be **watched** from the Intel Center, in
flight or at KSC. Watching does two things: it raises alerts about that
contact, and it auto-tasks your passive sensors to log an observation whenever
the contact enters their coverage, even during time warp.

### Alert types

**Predictive** (fire during your session, from your save's copy of the
contact):

- Contact entering range of one of your powered sensors
- Closest approach to one of your vessels: time and distance
- Imaging window open: target sunlit, below your camera's ceiling, inside its
  swath
- For contacts identified as recon sats: next overflight of each of your
  surface sites

**Change** (delivered at merge):

- Burned, docked, split, lost, orbit decaying
- New product available
- Went silent on ELINT, or started emitting

### Auto-tasking

- When a watch is added, the plugin precomputes pass windows **analytically**
  for the next 30 days of game time against every powered passive sensor you
  own, by propagating both orbits on rails. Per-frame sampling can't work at
  high warp.
- Each window becomes a stock 1.12 Alarm Clock alarm, so warp drops
  automatically before the pass.
- When a window opens, each passive sensor that meets its conditions (power,
  lighting, altitude, frames left) logs an `OBS`. Logging works for unloaded
  vessels on rails; no vessel switch is needed.
- Emitting sensors (radar, SAR) and jammers are **never** auto-tasked. They
  fire only when the player switches them on by hand.
- Windows are recomputed when your observer burns or the watch is edited.

### Limits

- **Watch slots:** 2 + tracking station level, plus 1 per vessel you own
  carrying a powered sensor, up to 10.
- **Passive vs. active watch:** a normal watch is passive. A **radar track**
  (radar switched on and pointed at a watched contact) gives tier 1 refreshes
  every pass but is visible: if the target owns a powered ELINT antenna in
  range, they get "You are being tracked by [agency]" at the next merge.

## Tech dossiers

Imaging a rival's hardware can help you catch up on tech you're behind on. It
never takes anything from the target, and it never helps a player who is ahead.

### How a dossier is earned

- A tier 3 product (camera pass or inspector image) shows the target's parts.
- For each part whose tech node the observer hasn't researched, the observer
  gains a **dossier** on that node.
- One dossier per node per player, ever. Dossiers from different rivals on the
  same node don't stack.
- Only against Neutral or Hostile agencies. Friendly agencies can trade
  tech-relevant data through normal diplomacy instead.

### What a dossier gives

1. **Science grant** when the dossier is earned:
   `grant = nodeCost × baseRate × gapFactor`, with `baseRate = 0.25` (config).
2. **Pre-purchased parts:** when the observer later researches that node, the
   photographed parts skip their funds entry cost. The merger adds them to the
   node's `purchased part = ` list in the `ResearchAndDevelopment` scenario.

### Gap factor

`gapFactor` measures how far behind the observer is on that branch: the number
of nodes the target has in the dossier node's branch minus the number the
observer has, divided by 3, clamped to [0, 1]. Level or ahead gives 0, so the
leader can't benefit.

### Why a science grant, not a cost discount

KSP has no partial research, and node costs come from the tech tree config, not
the save. A real per-node discount needs a Harmony patch on the research cost.
The science grant is about 20 lines of Python and plays almost the same. The
news line names the node ("Dossier on Advanced Rocketry: +45 science") so it
still feels specific. Revisit the Harmony patch only if players care.

### Detection by the target

If the target had radar coverage of the observer's vessel at the time of the
pass, the target's news reports "Your [vessel] was imaged by an [agency]
vehicle" (agency shown only if their contact on the observer is tier 2+).

## Diplomacy integration

Fog of war only applies between agencies that aren't Friendly. This keeps the
shared-universe feel with friends while making hostility costly.

| Relation | Their vessels in your save | Catalogue sharing | Notes |
|---|---|---|---|
| Friendly (both ways) | Real, current truth | Full: each side's contacts merged into the other's, best tier wins | Intel sharing is a treaty perk |
| Friendly (one way) | As Neutral | Your catalogue is shared to them, not back | Gives a reason to ask for reciprocity |
| Neutral | By catalogue tier | None | Default |
| Hostile | By catalogue tier | None | Same as Neutral for intel; existing hostility effects (relays, fuel pricing) unchanged |

- **Selling intel:** a contact or product can be transferred to another agency
  for funds through the existing transaction pipeline. The buyer's catalogue
  gets the contact at the seller's tier and epoch.

  **What moves is a merger-held catalogue entry, copied catalogue to
  catalogue. Nothing is ever read out of the seller's save.** A sale is the
  first time knowledge legitimately crosses between players, which makes it
  the obvious place to launder a doctored save into somebody else's
  catalogue: edit a contact locally, sell it, and the lie is now in the
  merger's own records under a second name. The seller's save says only
  *which* contact id is for sale and at what price; the merger looks up what
  that id actually contains. If the seller does not hold the contact, the
  sale fails.
- **Overflight services:** an agency can sell imaging of a requested target;
  this is a normal product sale, no new code.
- **Breaking friendship:** when a relation drops from Friendly, the former
  friend keeps everything already shared, frozen at its epoch. It goes stale
  from there.

## Dependencies and toolchain

Keep hard dependencies to small utility mods your friends may already have.
Larger mods are used as code references, not installed.

### Hard dependencies

| Mod | Used for |
|---|---|
| ModuleManager | EMCON patch, sensor patches on stock parts |
| HarmonyKSP | Hooks into map view drawing and the Alarm Clock; a research-cost patch later if wanted |
| ClickThroughBlocker | Windows that don't click through to the game |
| ToolbarController | Intel Center toolbar button |

### References only (read the code, don't depend on it)

| Mod | What to learn from it | Why not depend on it |
|---|---|---|
| BDArmory Plus | Radar cross-section calculation, radar and RWR displays, stealth (CC-BY-SA) | A full weapons mod that also needs Physics Range Extender |
| HullcamVDS Continued | Camera parts, filter framework | Filters reported to render black under OpenGL; write a custom render-texture pipeline instead |
| Tarsier Space Technology | Telescope zoom camera and GUI | Flagged as outdated on SpaceDock |

### Optional integrations

- **SCANsat** (lists 1.12.5): show your camera and SAR swath coverage of a body
  on its maps.
- **Kerbcast** (1.12.5): streams HullcamVDS camera feeds to a browser, a
  possible route to live views on the web dashboard.
- **Waterfall:** plume visuals show up naturally in IR renders if installed.
- **Kerbalism:** no conflict, but its EC model will make sensor power budgets
  harsher. Test with it.

### Toolchain

- Shaders (IR replacement, SAR re-binning, product degradation) are built into
  an asset bundle with the exact Unity version KSP 1.12.5 uses (2019.4 series).
  Get one trivial shader loading from a bundle in week one; it's the riskiest
  toolchain step.
- Part models: Blender + KSP PartTools, same Unity version.
- Merger: Python 3.11+, numpy for propagation and the passive coverage
  sampling.
- `age` for encryption if Option A is chosen in Phase 0.

## File layout and schemas

### Code repo additions (`ksp-club`)

```
merger/
  intel/
    catalogue.py      # load/save per-player catalogues, tier rules
    projection.py     # write contacts into each output save (placeholders, stripping)
    propagate.py      # patched-conic propagation incl. SOI transitions
    manoeuvre.py      # burn / dock / split / lost detection
    sensors.py        # detection rules, RCS checks, passive coverage sampling
    observations.py   # verify INTEL_LOG events against truth
    products.py       # PRODUCT nodes: geometry + quality numbers
    dossiers.py       # tech dossier grants
    news_filter.py    # per-recipient news
  data/
    sensors.json      # GENERATED from part cfgs; never hand-edit
  crypto.py           # age encrypt/decrypt (Phase 0, Option A)
plugin/KSPClubPlugin/
  Intel/
    ModuleClubSensor.cs
    ModuleClubEmcon.cs
    IntelLogger.cs        # OBS / BURN / EMIT / RECOVER / WATCH
    RcsCalculator.cs      # writes KSPCLUB_RCS at save
    PassPredictor.cs      # watch windows + Alarm Clock alarms
    ProductRenderer.cs    # off-screen spawn, render, degrade, cache
    IntelCenterWindow.cs
    SensorWindows.cs
    MapOverlays.cs
  Shaders/                # Unity project for the asset bundle
GameData/KSPClub/
  Parts/Intel/*.cfg
  Patches/KSPClub_EMCON.cfg
  Shaders/kspclub.shaders
tools/
  gen_sensors_json.py
```

### Saves repo additions (`ksp-club-saves`)

```
config/intel.json          # tunables: fogOfWar, minReportedDvMs, baseRate,
                           #           slots, debris seasons
config/merger.pub          # Option A only
intel/<id>.json(.age)      # catalogue per player (merger-owned)
output/<id>/news.json(.age)
```

### Catalogue schema (`intel/<id>.json`)

```json
{
  "player": "wade",
  "contacts": {
    "c-0019": {
      "targetPid": 2384712093,
      "owner": "ed",
      "ownerKnown": true,
      "tier": 2,
      "observedUT": 18403221.4,
      "source": "optical",
      "body": "Mun",
      "situation": "ORBITING",
      "orbit": { "SMA": 412000, "ECC": 0.003, "INC": 88.2, "LAN": 12.0, "AOP": 40.1, "MNA": 1.2, "EPH": 18403221.4 },
      "surface": null,
      "sizeClass": "L",
      "name": "Tug Bravo",
      "label": "Contact 19",
      "events": [ { "type": "burned", "window": [18100000, 18403221.4] } ],
      "products": [ "p-2026w51-0007" ],
      "watched": true
    }
  },
  "dossiers": [ "advRocketry" ],
  "nextContactNumber": 20
}
```

`targetPid` is the truth key and never leaves the merger in Option A: the
plugin only ever sees `contactId`. In Option B it's in the clear, which is
accepted.

### Plugin scenario additions (`KSPClubScenario`)

```
INTEL_LOG { OBS { ... } BURN { ... } EMIT { ... } RECOVER { ... } WATCH { ... } }
PRODUCT { ... }            // one per developed product
WATCHLIST { contact = c-0019 }
```

### Vessel node additions

- `KSPCLUB_RCS = 14.2` on every own vessel, written at save.
- `KSPCLUB_INTEL { contactId tier observedUT source }` on every projected
  contact.

## Implementation phases

Phases 0 to 3 are merger-only and testable without launching KSP. Each phase
ends playable: the club can run a season on it.

| Phase | Scope | Side | Done when |
|---|---|---|---|
| 0 | ~~Repo secrecy decision~~ (Option B), ~~per-recipient news~~, ~~debris cleanup change~~ **Done** | Merger, plugin (crypto) | A player can't learn a rival's vessel from the repo or the news |
| 1 | ~~Catalogue, tiers, projection with placeholder part, tracking station baseline~~ **Built** | Merger + `KSPClub.Contact` part cfg | Rivals appear as stale "Contact N" ghosts; Friendly agencies see each other fully |
| 2 | ~~Patched-conic propagation, manoeuvre and identity detection~~ **Built** | Merger | "Contact lost: burned between X and Y" appears in news, with no false alarms over a test season |
| 3 | `sensors.json` generation, detection rules, RCS, passive coverage sampling | Merger + tools | Fixture tests prove each rule; merge time stays under 2 minutes for 6 players |
| 4 | `ModuleClubSensor`, EMCON patch, `IntelLogger`, `RcsCalculator`, wave 1 part cfgs | Plugin | Wave 1 parts fly; logs and RCS appear in submitted saves |
| 5 | Observation verification, `PRODUCT` nodes, film recovery | Merger | Logged camera passes produce products only when geometrically valid |
| 6 | Product renderer (optical + camera first), Intel Center (Catalogue, Contact card, Products) | Plugin + shader bundle | Players open a developed image after a merge |
| 7 | Watch alerts: pass prediction, Alarm Clock, auto-tasking, Alerts tab, map overlays, Exposure tab | Plugin | A watched pass during 1,000× warp drops warp and logs an OBS |
| 8 | Wave 2 parts: IR, ELINT (bearings, fixes), jammer, recorder/downlink; IR shader | Both | Burns and transmitters are detectable and counterable |
| 9 | Tech dossiers, intel sales | Merger | Grants match the formula; leader gets nothing |
| 10 | Wave 3 parts: SAR re-binning, inspector cubesat, ground radar, stealth panels, chaff, camo; light curves | Both | SAR products show layover and shadow |
| 11 | Live sensor views; custom meshes for hero parts | Plugin + art | — |

Phases 4 and 1–3 can run in parallel once Phase 0 is decided: one person on the
merger, one in Unity.

## Testing

### Merger (pytest, no KSP needed)

- **Fixtures:** hand-built `.sfs` snippets for a coasting station, a tug that
  burns mid-week, a vessel crossing into Mun SOI, a docking, a split, a
  decaying low orbit, a landed base.
- **Recorded save pairs (two UTs each), to replace the synthetic fixtures.**
  Until these exist every tolerance and the Δv floor are provisional.

  | Pair | Must report | Sets |
  |---|---|---|
  | pure coast | nothing | the false-positive rate |
  | ~1 m/s burn | a manoeuvre | that the floor is not too high |
  | Mun SOI crossing | nothing | the patched-conic path |
  | low orbit with drag | decaying, not burned | the atmosphere rule |
  | dock | docked | identity tracking |
  | undock | split | identity tracking |
  | physics load-in, no burn | nothing | `minReportedDvMs` |
  | Kerbal EVA and re-board | nothing | `minReportedDvMs` |
  | small-part decouple | nothing | `minReportedDvMs` |
  | 0.1 m/s RCS nudge | nothing | `minReportedDvMs` |

  The last four set the floor: it goes just above the largest Δv any of them
  produces. The 1 m/s pair is the ceiling it must stay under. If those two
  bracket each other the floor is impossible and the honest answer is to
  report the nudges and say what they are.
- **Propagation:** compare `propagate.py` against positions recorded from real
  KSP saves taken at two UTs with no burn. Error budget: under 1 km after 30
  days for a Mun orbit.
- **Manoeuvre detection:** zero flags across a recorded coast-only season; a
  flag for every recorded burn above `minReportedDvMs`, and none below it.
- **Projection:** for each tier, assert exactly which fields survive in the
  output vessel node. A tier 1 output must contain no crew, resources, name or
  real parts.
- **Leak test:** for every output save and news file, scan for any rival
  `persistentId`, vessel name or Kerbal name the recipient shouldn't know. Run
  in CI on every merge. **Built** as `merger/merge/leaks.py` and
  `ksp-club leaks --strict`; it reports today and gates once Phase 1 lands.
- **Detection rules:** table-driven tests per sensor with geometry known to
  pass and fail (just inside and just outside range, sunlit and dark, ceiling).
- **Determinism:** the same inputs produce byte-identical outputs.
- **Performance:** a synthetic 6-player, 200-vessel universe merges in under 2
  minutes.

### Plugin (in game)

- Each wave 1 part on a test craft: power draw, EMCON toggle, `OBS` written on
  shot, `BURN` written on a burn.
- RCS written at save; values plausible for a probe, a station and a decoy.
- Product renderer: one image per sensor type from a fixed `PRODUCT` fixture,
  compared by eye against a reference image.
- Watch: alarm created, warp drops, `OBS` logged for an unloaded observer
  during 1,000× warp.
- Shader bundle loads on Windows, macOS and Linux (OpenGL), since the Hullcam
  filters are reported to fail under OpenGL.

### Club playtest

Run one short season (3 to 4 merges) on wave 1 before building wave 2. Watch
for: whether stale ghosts confuse more than they excite, whether anyone builds
a spy sat unprompted, and whether merges stay fast.

## Open questions

- [ ] Encryption (Option A) or honor system (Option B)?
- [ ] Should Friendly agencies share catalogues automatically, or only by an
      explicit treaty action?
- [ ] `minReportedDvMs`: set from recorded save pairs for a physics load-in
      with no burn, a Kerbal EVA and re-board, a small-part decouple, and a
      0.1 m/s RCS nudge. The floor must sit above all four. Until those exist
      the 0.5 m/s default is provisional.
- [ ] Starting values for the manoeuvre tolerances: confirm against real saves
      before Phase 2 ships.
- [ ] Is 10 minutes of game time a fine enough step for passive coverage, or do
      fast low-orbit passes slip through?
- [ ] Watch slots formula: too generous or too tight for a group of this size?
- [ ] Dossier `baseRate` of 0.25: tune after the first season.
- [ ] Should intel sales be allowed with Hostile agencies (double agents), or
      Neutral only?
- [ ] Which Unity 2019.4 patch version exactly matches KSP 1.12.5? Check
      `KSP_Data` before building the first bundle.


---

## Addenda from building Phase 1

Four rules were not in the original plan and had to be added. Each one is here
because leaving it out produced a wrong save, not because it seemed tidy.

1. **A contact observed after a player's subspace UT is not shown.** Subspace
   time and observation age are two separate staleness clocks and they stack.
   Without this, a player behind in subspace time is handed a contact observed
   in their own future.

2. **The sweep runs in the observer's subspace, not the canonical one.** The
   first implementation swept the canonical-UT universe and gave Wade 67
   contacts on craft that had not launched yet in his timeline. Sweeping each
   player's own projected list dropped that to the handful that genuinely
   exist for them.

3. **The roster is scoped to crew you can see.** Vessels were filtered but the
   Kerbal roster was not, so every player still received every rival's crew
   list — programme size and who is flying this week, free. The roster now
   carries your own Kerbals plus whoever is aboard something you can see in
   full.

4. **`extract` skips vessels carrying `KSPCLUB_INTEL`.** Ghosts are written
   into a player's save, so they come back in next week's submission looking
   like ordinary vessels. Claiming one would hand the observer a free copy of
   the craft they were only watching.

Two bugs found along the way that are not about intel at all:

- **Dangling crew.** Every output save in the live repo crews two of Wade's
  vessels with Jebediah and Valentina, who are in nobody's roster — including
  in the submissions, so the damage predates the merger's current code. KSP
  loads such a save without complaint and the seats are simply empty forever.
  The merge now warns (`_check_crew_integrity`). Moot after the world restart.

- **Unwrapped mean anomaly.** 164 of 174 orbits in the universal state carry
  `MNA` well outside -pi..pi (max 1252.7), which the subspace propagation
  produces and KSP appears to tolerate. Worth normalising before Phase 2,
  since manoeuvre detection compares mean anomaly at epoch and a wrapped
  comparison against an unwrapped value would false-alarm on everything.


## Round 2 additions (Dec 20, 2026)

### Audit coverage

`ksp-club leaks` now checks five channels, not two:

| Channel | What it checks |
|---|---|
| Vessel nodes | Owner entitlement; and for an earned contact, that the node honours the tier it claims (part count, placeholder part, crew, resource levels, agency name, plaque) |
| Kerbal roster | Owner entitlement |
| Flags | Plaque text and `placedBy` scanned for rival names |
| `KSPClubScenario` | Tanker configs, transactions, trades and ownership lists scanned for rival names |
| `ContractSystem` | Rescue and docking contracts scanned for rival vessel and Kerbal names |
| News feeds | Per-event entitlement |

The last three use a token scan: every rival's vessel names, crew names and
agency name become forbidden words for a recipient who is not entitled to
them, minus anything they earned at tier 2 or better. Tokens shorter than 5
characters are not hunted, because they match everything.

### Leaks found and fixed

1. **Flag plaques.** Kent's Mun flag carries `PlaqueText = project nominal is
   here on the mun` and `placedBy = Kent Kerman` — the agency and a crew name,
   in free text, on a vessel that a telescope could only tell you was a flag.
   Plaque fields are now blanked below tier 3. Reading a plaque means standing
   in front of it, which turns a landing site into a reconnaissance target.

2. **Stale ownership lists.** `KSPClubScenario.OWNED_KERBALS` in Kent's save
   named six of Wade's Kerbals. The plugin claims on sight and never
   un-claims, so these lists accumulate craft that were recovered and Kerbals
   that turned out to be somebody else's. Both lists are now pruned against
   the rebuilt save: 28 stale names and 86 stale ids dropped from Kent's
   alone. This is the same stale-by-name reference that once let one player's
   entry claim another player's Kerbal.

### The ownership ledger

`extract` no longer takes a submission's word for what it contains. The
previous universal state is read first and supplies `persistentId → owner`;
a vessel the ledger assigned to somebody else is refused with an orphan
warning however the file is marked, including when `KSPCLUB_INTEL` has been
deleted and `playerID` rewritten and the plugin's own `OWNED_VESSELS` vouches
for it. Craft the ledger has never seen are new launches and pass normally,
so this costs nothing in ordinary play. On the current saves it refuses 11
vessels, all of them rival craft that arrived in an output save before fog of
war existed and were claimed by the recipient's plugin.

### Mean anomaly

`wrap_angle` and `angle_difference` in `merger/merge/subspace.py`, with tests.
Stored values are **not** rewritten: KSP copes with unwrapped mean anomaly,
and rewriting every orbit in every save to tidy a number nothing reads is a
large change with no upside. Phase 2 must compare angular elements through
`angle_difference`, or it will flag a burn on every coasting vessel whose
mean anomaly has wound past 2*pi — which is 164 of the 174 currently in the
world.
