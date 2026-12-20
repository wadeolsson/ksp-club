"""
Subspaces — per-player universe time.

The club's original model forced every player to a single canonical UT (the max
across all submissions). That made the game synchronous in the worst way: a
player who played one hour got teleported forward to wherever the most active
player had reached.

A subspace is simply the UT a player's universe sits at. Each player has their
own. The merge projects everyone else's vessels *into* that subspace rather than
dragging the player out of it.

Rules
-----
1. Time only moves forward. A player is never rewound, no matter what mode they
   are in. This is what makes the merge unconditionally safe: nothing that has
   already happened in a player's save can be un-happened.

2. A player may voluntarily sync forward to another player's subspace. This is
   how two people get to the same clock in order to play a live session.

3. A vessel exists in your subspace only if it had launched by your UT
   (``lct <= target_ut``). You never see a craft that has not been built yet.

Sync modes (per player, from players.json)
------------------------------------------
``free``        stay at your own UT. The default. Fully asynchronous.
``leading``     jump to the furthest-ahead player. The old behaviour.
``<player_id>`` match that player's UT, forward only. Use to rendezvous.

An optional ``maxAdvance`` (seconds) caps how far a player can be pulled forward
in a single merge, so a long absence becomes a gentle catch-up rather than a
teleport.
"""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass

from merger.sfs.parser import Node
from merger.merge.time import advance_vessel


SYNC_FREE = "free"
SYNC_LEADING = "leading"

# A day in KSP is 6 hours.
KSP_DAY = 6 * 3600


@dataclass
class Subspace:
    """Where one player's universe sits, and where this merge will put it."""

    player_id: str
    source_ut: float          # the UT they actually submitted at
    target_ut: float          # the UT their rebuilt save will be written at
    mode: str                 # the sync mode that produced target_ut
    note: str = ""            # human-readable explanation, for the merge report
    horizon: str = "strict"   # what this player may see of craft from their future

    @property
    def advanced(self) -> float:
        """How far forward this merge moves the player, in seconds."""
        return self.target_ut - self.source_ut


def resolve(
    uts: dict[str, float],
    sync_config: dict[str, dict] | None = None,
) -> tuple[dict[str, Subspace], list[str]]:
    """
    Work out each player's target UT for this merge.

    Args:
        uts:         {player_id: the UT they submitted at}
        sync_config: {player_id: {"sync": mode, "maxAdvance": seconds}}

    Returns:
        ({player_id: Subspace}, warnings)
    """
    sync_config = sync_config or {}
    warnings: list[str] = []

    if not uts:
        return {}, warnings

    max_ut = max(uts.values())
    subspaces: dict[str, Subspace] = {}

    for pid, own_ut in uts.items():
        cfg = sync_config.get(pid) or {}
        mode = str(cfg.get("sync", SYNC_FREE)).strip() or SYNC_FREE
        max_advance = _positive_float(cfg.get("maxAdvance", 0))
        horizon = str(cfg.get("horizon", HORIZON_STRICT)).strip() or HORIZON_STRICT

        if horizon not in (HORIZON_STRICT, HORIZON_ALL):
            warnings.append(
                f"{pid}: unknown horizon '{horizon}' — using '{HORIZON_STRICT}'."
            )
            horizon = HORIZON_STRICT

        if mode == SYNC_FREE:
            target = own_ut
            note = "staying in own subspace"

        elif mode == SYNC_LEADING:
            target = max_ut
            note = "syncing to the leading subspace"

        elif mode in uts:
            target = uts[mode]
            note = f"syncing to {mode}'s subspace"
            if target < own_ut:
                warnings.append(
                    f"{pid}: cannot sync back to {mode} "
                    f"({_fmt_days(own_ut - target)} behind) — time only moves forward. "
                    "Staying put."
                )

        else:
            target = own_ut
            note = "staying in own subspace"
            warnings.append(
                f"{pid}: sync target '{mode}' is not a player who submitted — "
                "treated as 'free'."
            )

        # Rule 1 — never rewind.
        target = max(target, own_ut)

        # Optional catch-up cap.
        if max_advance > 0 and (target - own_ut) > max_advance:
            target = own_ut + max_advance
            note += f", capped at {_fmt_days(max_advance)}/merge"

        subspaces[pid] = Subspace(
            player_id=pid,
            source_ut=own_ut,
            target_ut=target,
            mode=mode,
            note=note,
            horizon=horizon,
        )

    return subspaces, warnings


# Natural objects — asteroids and comets. They are not built by anyone, so the
# "had it launched yet?" rule does not apply to them, and KSP stores their
# orbital epoch at spawn time (often far in the future), so they are also
# excluded from the backward-projection warning.
NATURAL_TYPES = {"SpaceObject"}

HORIZON_STRICT = "strict"
HORIZON_ALL = "all"


def project_vessels(
    vessels: list[Node],
    target_ut: float,
    horizon: str = HORIZON_STRICT,
) -> tuple[list[Node], list[str]]:
    """
    Produce a copy of ``vessels`` as seen from a subspace sitting at target_ut.

    Every vessel is deep copied and propagated to target_ut. Propagation is
    exact for on-rails Keplerian motion in either direction, because each ORBIT
    carries its own EPH epoch.

    horizon controls what a player behind the leading edge is allowed to see:

    ``strict``  (default) craft that had not launched by target_ut are omitted.
                Causally honest: you never see a ship that does not exist yet.
    ``all``     show everything, projected. Keeps the sky populated for a player
                who is a long way behind, at the cost of showing craft from
                their future.

    Returns (projected_vessels, warnings).
    """
    projected: list[Node] = []
    warnings: list[str] = []
    not_yet_launched = 0
    backward = 0
    backward_worst = 0.0

    for vessel in vessels:
        is_natural = (vessel.get("type", "") in NATURAL_TYPES)

        if horizon == HORIZON_STRICT and not is_natural:
            lct = _float_or_none(vessel.get("lct"))
            if lct is not None and lct > target_ut:
                # Not built yet, as far as this subspace is concerned.
                not_yet_launched += 1
                continue

        clone = copy.deepcopy(vessel)

        orbit = clone.get_child("ORBIT")
        if orbit is not None and not is_natural:
            eph = _float_or_none(orbit.get("EPH"))
            if eph is not None and target_ut < eph:
                backward += 1
                backward_worst = max(backward_worst, eph - target_ut)

        warnings.extend(advance_vessel(clone, target_ut))
        projected.append(clone)

    if not_yet_launched:
        warnings.append(
            f"{not_yet_launched} vessel(s) not yet launched at this subspace's UT — omitted."
        )
    if backward:
        warnings.append(
            f"{backward} vessel(s) projected backward by up to {_fmt_days(backward_worst)}. "
            "Positions are extrapolated and will be wrong for any craft that "
            "manoeuvred in that interval."
        )

    return projected, warnings


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _float_or_none(raw: str | None) -> float | None:
    if raw is None:
        return None
    try:
        return float(raw)
    except (TypeError, ValueError):
        return None


def _positive_float(raw) -> float:
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return 0.0
    return value if value > 0 else 0.0


def _fmt_days(seconds: float) -> str:
    """Format a duration in KSP days (6h), which is how players think about time."""
    days = seconds / KSP_DAY
    if days < 1:
        return f"{seconds / 3600:.1f}h"
    return f"{days:.1f}d"


# --- mean anomaly ---------------------------------------------------------

TAU = 2.0 * math.pi


def wrap_angle(radians: float) -> float:
    """
    Fold an angle into -pi..pi.

    KSP's saves do not keep mean anomaly in that range — 164 of the 174
    orbits in the club's current world state are outside it, one as far out
    as 1252 radians — and the propagation here adds to it rather than
    wrapping. The game copes, so stored values are left exactly as they are:
    rewriting every orbit in every save to tidy a number nothing reads would
    be a large change with no upside and a real chance of breaking a craft.

    Comparisons are the problem. 0.01 and 2*pi + 0.01 are the same direction,
    and a subtraction says they are six radians apart, so Phase 2's manoeuvre
    detection would flag a burn on every coasting vessel it looked at. Wrap
    at the point of comparison, never on the way into a file.
    """
    return (radians + math.pi) % TAU - math.pi


def angle_difference(a: float, b: float) -> float:
    """
    The shortest signed turn from `b` to `a`, in -pi..pi.

    Use this for every angular element — mean anomaly, LAN, argument of
    periapsis — rather than subtracting the stored numbers.
    """
    return wrap_angle(a - b)
