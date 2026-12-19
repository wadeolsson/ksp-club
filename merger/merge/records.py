"""
First-to records — the club's hall of fame.

KSP already tracks every milestone a career reaches, in the ProgressTracking
scenario, and stamps each one with the UT at which it happened. That gives the
club a space race for free: compare those timestamps across players and you know
who got somewhere first.

Two clocks, two leaderboards
---------------------------
Subspaces mean players sit at different universe times, so "first" is genuinely
ambiguous, and the two readings reward different things:

**Claimed** — the merge at which an agency first reported the milestone. Awarded
on arrival and never revised. This is the *race*: get to the Mun before Ed does
this week, or he keeps the plaque forever.

**Program time** — the UT within that agency's own career, i.e. how long after
founding they managed it. This is *efficiency*: an agency that reaches Mun orbit
on day 9 of its program did something a slower agency cannot undo by grinding.

Both are recorded for every milestone. Awarding on claim order is deliberate: a
record that can be taken away retroactively, months after it was announced,
creates no urgency to play, and a club that nobody plays is the actual failure
mode this project has already lived through once.

Storage
-------
``records/halloffame.json`` in the saves repo. Claims are permanent, so this
file is the club's memory and is only ever appended to.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from merger.sfs.parser import Node
from merger.merge.layers import PlayerContribution


# Keys KSP uses to stamp a completion time. Which one appears depends on
# whether the feat was done by a crew or by a probe.
_TIME_KEYS = ("completedManned", "completed", "reached")

# Milestones worth a plaque, in the order a space programme meets them.
# Key is "<node>" or "<body>/<sub-node>" as ProgressTracking stores it.
#
# Curated rather than exhaustive: KSP records plenty that is not an achievement
# (Kerbin/SurfaceEVA fires when a Kerbal steps off the pad in the tutorial).
MILESTONES: list[tuple[str, str, int]] = [
    # key,                       display name,                       points
    ("FirstLaunch",              "First launch",                        1),
    ("ReachedSpace",             "First flight to space",               5),
    ("Kerbin/Orbit",             "First Kerbin orbit",                 10),
    ("Kerbin/ReturnFromOrbit",   "First return from orbit",            10),
    ("Kerbin/Rendezvous",        "First orbital rendezvous",           15),
    ("Kerbin/Docking",           "First orbital docking",              15),
    ("Kerbin/Spacewalk",         "First spacewalk",                    10),
    ("Kerbin/BaseConstruction",  "First orbital construction",         20),
    ("Mun/Flyby",                "First Mun flyby",                    15),
    ("Mun/Orbit",                "First Mun orbit",                    20),
    ("Mun/Landing",              "First Mun landing",                  30),
    ("Mun/FlagPlant",            "First flag on the Mun",              15),
    ("Mun/ReturnFromSurface",    "First return from the Mun",          35),
    ("Minmus/Orbit",             "First Minmus orbit",                 20),
    ("Minmus/Landing",           "First Minmus landing",               30),
    ("Minmus/ReturnFromSurface", "First return from Minmus",           35),
    ("Duna/Flyby",               "First Duna flyby",                   40),
    ("Duna/Orbit",               "First Duna orbit",                   50),
    ("Duna/Landing",             "First Duna landing",                 75),
    ("Duna/ReturnFromSurface",   "First return from Duna",            100),
    ("Ike/Landing",              "First Ike landing",                  60),
    ("Eve/Flyby",                "First Eve flyby",                    40),
    ("Eve/Orbit",                "First Eve orbit",                    50),
    ("Eve/Landing",              "First Eve landing",                  75),
    ("Gilly/Landing",            "First Gilly landing",                60),
    ("Moho/Orbit",               "First Moho orbit",                   70),
    ("Moho/Landing",             "First Moho landing",                 90),
    ("Dres/Orbit",               "First Dres orbit",                   70),
    ("Dres/Landing",             "First Dres landing",                 90),
    ("Jool/Flyby",               "First Jool flyby",                   80),
    ("Jool/Orbit",               "First Jool orbit",                  100),
    ("Laythe/Landing",           "First Laythe landing",              120),
    ("Vall/Landing",             "First Vall landing",                100),
    ("Tylo/Landing",             "First Tylo landing",                150),
    ("Bop/Landing",              "First Bop landing",                  90),
    ("Pol/Landing",              "First Pol landing",                  90),
    ("Eeloo/Orbit",              "First Eeloo orbit",                 110),
    ("Eeloo/Landing",            "First Eeloo landing",               140),
]

_DISPLAY = {key: name for key, name, _ in MILESTONES}
_POINTS = {key: points for key, _, points in MILESTONES}
_ORDER = {key: i for i, (key, _, _) in enumerate(MILESTONES)}

KSP_DAY = 6 * 3600


@dataclass
class Claim:
    """One milestone, held by one agency, permanently."""

    key: str
    player: str
    claimed_on: str            # ISO date of the merge that awarded it
    program_ut: float          # UT within that agency's own career

    def to_json(self) -> dict:
        return {
            "player": self.player,
            "claimedOn": self.claimed_on,
            "programUt": self.program_ut,
        }


@dataclass
class HallOfFame:
    claims: dict[str, Claim] = field(default_factory=dict)
    # Milestones reached by someone who was not first: key -> {player: ut}
    also_reached: dict[str, dict[str, float]] = field(default_factory=dict)

    # -- persistence ------------------------------------------------------

    @classmethod
    def load(cls, path: str | Path) -> "HallOfFame":
        path = Path(path)
        if not path.exists():
            return cls()

        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return cls()

        hof = cls()
        for key, raw in (data.get("claims") or {}).items():
            if not isinstance(raw, dict) or not raw.get("player"):
                continue
            hof.claims[key] = Claim(
                key=key,
                player=str(raw["player"]),
                claimed_on=str(raw.get("claimedOn", "")),
                program_ut=_as_float(raw.get("programUt")),
            )
        for key, raw in (data.get("alsoReached") or {}).items():
            if isinstance(raw, dict):
                hof.also_reached[key] = {
                    str(p): _as_float(u) for p, u in raw.items()
                }
        return hof

    def write(self, path: str | Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "claims": {
                k: self.claims[k].to_json()
                for k in sorted(self.claims, key=lambda x: _ORDER.get(x, 999))
            },
            "alsoReached": self.also_reached,
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
            f.write("\n")

    # -- queries ----------------------------------------------------------

    def points_for(self, player_id: str) -> int:
        return sum(
            _POINTS.get(key, 0)
            for key, claim in self.claims.items()
            if claim.player == player_id
        )

    def standings(self, player_ids: list[str]) -> list[tuple[str, int, int]]:
        """[(player, firsts, points)], best first."""
        rows = [
            (pid,
             sum(1 for c in self.claims.values() if c.player == pid),
             self.points_for(pid))
            for pid in player_ids
        ]
        return sorted(rows, key=lambda r: (-r[2], -r[1], r[0]))

    def fastest(self, key: str) -> list[tuple[str, float]]:
        """Program times for one milestone, quickest first."""
        times: dict[str, float] = {}
        claim = self.claims.get(key)
        if claim:
            times[claim.player] = claim.program_ut
        times.update(self.also_reached.get(key, {}))
        return sorted(times.items(), key=lambda kv: kv[1])


# ---------------------------------------------------------------------------
# Reading achievements out of a save
# ---------------------------------------------------------------------------

def read_achievements(contrib: PlayerContribution) -> dict[str, float]:
    """
    {milestone key: UT it was reached} for one player.

    Only milestones in MILESTONES are returned, so the catalogue is the single
    place that decides what counts.
    """
    scenario = contrib.scenarios.get("ProgressTracking")
    if scenario is None:
        return {}

    progress = scenario.get_child("Progress")
    if progress is None:
        return {}

    found: dict[str, float] = {}

    for node in progress.children:
        # Top-level milestone, e.g. ReachedSpace
        when = _completion_time(node)
        if node.name in _DISPLAY and when is not None:
            found[node.name] = when

        # Per-body sub-milestones, e.g. Mun/Landing
        for sub in node.children:
            key = f"{node.name}/{sub.name}"
            if key not in _DISPLAY:
                continue
            sub_when = _completion_time(sub)
            if sub_when is not None:
                found[key] = sub_when

    return found


def _completion_time(node: Node) -> float | None:
    for key in _TIME_KEYS:
        raw = node.get(key)
        if raw is None:
            continue
        try:
            return float(raw)
        except ValueError:
            continue
    return None


# ---------------------------------------------------------------------------
# Awarding
# ---------------------------------------------------------------------------

def update(
    hof: HallOfFame,
    contributions: dict[str, PlayerContribution],
    merge_date: str,
) -> list[str]:
    """
    Award any milestone nobody holds yet, and record everyone else's program
    time for it. Existing claims are never reassigned.

    Mutates `hof`. Returns announcement lines for the news feed.
    """
    announcements: list[str] = []

    reached: dict[str, dict[str, float]] = {}
    for player_id, contrib in contributions.items():
        for key, ut in read_achievements(contrib).items():
            reached.setdefault(key, {})[player_id] = ut

    for key in sorted(reached, key=lambda k: _ORDER.get(k, 999)):
        by_player = reached[key]

        if key not in hof.claims:
            # Unclaimed: the earliest program time among those reporting it now
            # wins. Within a single merge there is no claim order to go on, so
            # program time is the only fair tiebreak.
            winner, winner_ut = min(by_player.items(), key=lambda kv: (kv[1], kv[0]))
            hof.claims[key] = Claim(
                key=key, player=winner, claimed_on=merge_date, program_ut=winner_ut,
            )
            announcements.append(
                f"{_DISPLAY[key]} — claimed by {winner}, "
                f"{describe_program_time(winner_ut)}"
            )

        holder = hof.claims[key].player
        others = {p: ut for p, ut in by_player.items() if p != holder}
        if others:
            existing = hof.also_reached.setdefault(key, {})
            for player_id, ut in others.items():
                if player_id not in existing:
                    existing[player_id] = ut

    return announcements


def _as_float(raw, default: float = 0.0) -> float:
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


def format_program_time(ut: float) -> str:
    """
    A compact "how far into their programme" label, for tables.

    Early milestones all land inside the first KSP day — sometimes the first
    minute — so the unit has to scale right down.
    """
    if ut < 60:
        return f"{ut:.0f}s"
    if ut < 3600:
        return f"{ut / 60:.0f}m"
    if ut < KSP_DAY:
        return f"{ut / 3600:.1f}h"
    return f"day {ut / KSP_DAY:.0f}"


def describe_program_time(ut: float) -> str:
    """The same thing as a phrase, for the news feed."""
    if ut < 60:
        return f"{ut:.0f} seconds in"
    if ut < 3600:
        return f"{ut / 60:.0f} minutes in"
    if ut < KSP_DAY:
        return f"{ut / 3600:.1f} hours in"
    return f"on day {ut / KSP_DAY:.0f}"


def display_name(key: str) -> str:
    return _DISPLAY.get(key, key.replace("/", " "))


def points(key: str) -> int:
    return _POINTS.get(key, 0)


def sort_order(key: str) -> int:
    return _ORDER.get(key, 999)
