# Intel, sensors and reconnaissance

Design notes and rationale. Nothing here is built yet.

The build plan that came out of these notes is in
[intel-update-plan.md](intel-update-plan.md): phases, schemas, part
waves and tests. Read that one to build; read this one to understand
why it is shaped that way.

## The core idea

Fog of war usually means hiding things that are happening *now*. An
asynchronous club cannot do that, because nothing happens now — information
only moves when the merge runs.

So don't fight it. **Make staleness the mechanic.** Every fact you hold about a
rival has an age, and your sensors decide how old it is. You are not denied
information; you are given *out-of-date* information, and closing that gap is
what you spend money and launches on.

This is a much better fit than concealment, for three reasons:

1. It is physically honest. Real space situational awareness is exactly this:
   a catalogue of contacts, each with an epoch, decaying in usefulness.
2. It is nearly free to build. The merge already projects every vessel into the
   recipient's subspace from its own `EPH` epoch. Fog of war is that same code
   path with a staleness offset instead of zero.
3. It gives every sensor a clear job: reduce the age, or increase the detail, of
   one line in your catalogue.

## What each sensor is actually for

The interesting design space is not "range and power". It is that different
instruments answer **different questions**, and no single one answers them all.

| Sensor | Answers | Gives you | Cannot |
|---|---|---|---|
| **Ground radar / DSN** | "Is anything in Kerbin space?" | Orbit, crude. No identity. | Reach past Minmus |
| **Orbital radar** | "Is something *there*?" | Orbital elements, size class | Tell a station from a decoy |
| **Optical telescope** | "What is it?" | Type, name, rough configuration | See through a body; work at bad phase angles |
| **Recon camera** | "What is it *doing*?" | Part count, crew, cargo, tanker status | Work without a close overflight |
| **ELINT antenna** | "Who is talking?" | Existence and bearing of any transmitter | Find anything running silent |

The point of the hierarchy is that each tier is *cheap at answering its own
question and useless at the others*. Radar tells you a 300 km orbit is occupied
but not by what. A telescope names it but cannot count its crew. Only a camera
pass tells you the station has a full fuel load — and for that you have to fly
there.

**ELINT is the most interesting one**, because it inverts the usual tradeoff: it
costs the *target* something. Anything routing through CommNet is radiating.
Using your relay network efficiently makes you visible; running silent makes you
safe and blind. That decision belongs to the player being watched, which is
rare and good.

## Intel as a decaying asset

A contact in your catalogue holds: what you learned, the UT you learned it, and
which sensor produced it. Then decay falls out of orbital mechanics for free:

- A **known orbit stays accurate indefinitely** if the target does not burn. You
  can track a station for a season off one good observation.
- An **active craft goes stale immediately**. A tug that manoeuvres invalidates
  everything you knew the moment it lights up.

So the half-life of intelligence is set by the target's behaviour, not by a
decay constant someone picked. That is the good kind of mechanic: nobody has to
balance it.

### Losing contact is itself intelligence

The best thing in this whole design. If your predicted position for a contact
and your fresh observation disagree, **they burned**. You do not know where they
went or why, but you know they moved, and when.

That gives the club a genuine intelligence product: not "Ed's tug is at X" but
"Ed's tug left Mun orbit some time in the last nine days." Which is how it
actually works, and it is computable exactly — propagate the old elements to the
observation UT and compare. No new physics, no judgement call.

It also means **a manoeuvre is a tell**. Burning near a rival's sensor coverage
announces that something is happening, even if it conceals what.

## Spy missions

The thing to get right is that an overflight must be **provable from save data**,
so nobody has to referee.

A reconnaissance pass is verified by asking: did this vessel's orbit carry it
over that target, below the camera's altitude ceiling, at an acceptable angle,
with the instrument powered? Every term is in the save or in the part config.
The merger can check it honestly and issue the resulting image as a news event.

What makes this genuinely good is that **it is an orbital mechanics problem, not
a fetch quest**:

- Photographing a polar base requires a polar orbit
- Repeat coverage of one site requires a resonant ground track
- Good imagery wants consistent lighting, which means a sun-synchronous orbit
- Low passes get resolution and cost station-keeping

None of that needs new rules. It is the game KSP already is, pointed at a target
that matters.

It also closes a loop with the launch facilities already built: **Woomerang's
high latitude makes polar reconnaissance cheap**, while the KSC's equatorial pad
makes it expensive. The agency with the northern pad is the natural
reconnaissance power, and nobody had to legislate that. If one agency holds the
only polar-capable site, selling overflight imagery becomes a real business.

### Mission types that follow

- **Site survey** — image a rival's surface base. Reveals its part count and
  whether it is crewed and growing.
- **Orbital inspection** — close pass on a station. Reveals cargo and fuel.
- **Pattern of life** — image the same site across several merges. Reveals
  whether it is being expanded, which is strategic rather than tactical intel.
- **Launch detection** — ELINT or radar coverage over a rival's pad reports
  *that* they launched and roughly when, before you know what it was.

## Counter-intelligence

Every sensor should have an answer, or the watched player is just a victim.

- **Know when you are overflown.** Your own radar sees their recon satellite
  coming, so you can time activities around the pass — the real-world behaviour,
  and free drama.
- **Decoys.** A cheap satellite that reads as a station on radar and as junk on
  camera. This is exactly why the sensor hierarchy has to exist: without tiers,
  decoys are meaningless.
- **Run silent.** Power down transmitters to defeat ELINT, at the cost of
  CommNet.
- **Break track.** A small burn invalidates a rival's catalogue entry — but the
  burn itself is a tell.
- **Bury the signal.** Lots of debris in similar orbits makes radar contacts
  ambiguous. Suddenly leaving your spent stages up there has a use.

## Parts to build

Stats chosen so each drives its own mechanic rather than being flavour.

| Part | Key stat | Drives |
|---|---|---|
| Deployable radar dish | detection range vs target size | What you can see at all |
| Optical telescope | aperture → classification range | Whether a contact gets a name |
| Nadir recon camera | ground resolution, swath width | Required altitude and orbit |
| Wide-field ELINT antenna | field of view, sensitivity | Passive detection of transmitters |
| Film/data return canister | capacity | Forces return missions or relay downlink |
| Ground radar station | always-on local coverage | Baseline home awareness |

Two notes on building these:

- **Configs get you most of the way.** A new part is a `.cfg` plus a model, and
  KSP is happy to reuse stock models — a radar dish is a reskinned relay
  antenna, a telescope is a survey scanner. Config-only versions of all six are
  cheap and let the mechanics be tested before any art exists.
- **Meshes are a separate skill.** Custom models mean Blender and Unity's part
  tools. Worth doing for the hero parts (the camera, the big telescope) once the
  mechanics have proven out, not before.

The **film return canister** deserves attention: imagery that must be physically
returned, or downlinked through a relay you own, makes the intel loop a round
trip rather than a flyby. It also gives the relay network a second job and makes
the fuel economy matter to the spy game.

## How this hooks into what exists

Most of the plumbing is already there:

- `merge/subspace.py` already projects per recipient from each orbit's own
  epoch. Staleness is a parameter, and `horizon` is already a visibility knob.
- `AgencyCommNet` already walks relay power per agency — ELINT is a short step
  from code that already knows who is transmitting.
- The transaction pipeline already moves funds between agencies, so selling
  intel or overflight services needs no new settlement path.
- The news feed already publishes per-merge events, which is where imagery and
  "contact lost" reports belong.
- `records/halloffame.json` established the pattern for club state that persists
  across merges — a contact catalogue is the same shape.

## Suggested order

1. **Contact catalogue in the merger.** Per-player intel file, staleness applied
   at projection. Fully testable without the game, and it is the foundation
   everything else sits on.
2. **Manoeuvre detection.** Pure maths on data already present. Highest
   interest-per-line in the whole design.
3. **Config-only sensor parts** with stock models, so the mechanics can be
   played before any art exists.
4. **Overflight verification** for camera passes.
5. **Custom meshes** for the hero parts, once the mechanics have earned them.

Steps 1 and 2 need no new parts and no in-game testing at all.
