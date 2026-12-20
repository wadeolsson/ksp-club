"""
What every agency sees for free: the KSC tracking station.

Nobody should start the season blind, and a club where the first detection
requires a launch is a club where nothing happens for three weeks. So the
tracking station gives a floor, and upgrading it is the cheapest intelligence
you will ever buy.

It is deliberately a *poor* sensor. It sees snapshots at merge time rather
than passes, it cannot see past Kerbin's neighbourhood until it is fully
upgraded, and it cannot see the ground at all — a ground radar is horizon
limited, which is precisely why a rival's surface base stays secret until
somebody flies a camera over it.
"""

from __future__ import annotations

from dataclasses import dataclass

from merger.intel import catalogue as cat
from merger.sfs.parser import Node


SOURCE = "trackingstation"

TRACKING_STATION = "SpaceCenter/TrackingStation"

KERBIN_RADIUS_M = 600_000.0

# REF indices for the bodies inside Kerbin's neighbourhood.
KERBIN, MUN, MINMUS = "1", "2", "3"

# A level 1 station only reaches low orbit.
LOW_ORBIT_CEILING_M = 250_000.0

# Vessels the baseline never reports. Debris and asteroids would bury the
# catalogue in noise, and a flag is not intelligence.
IGNORED_TYPES: frozenset[str] = frozenset({
    "Debris", "SpaceObject", "Flag", "EVA", "Unknown",
})

# A ground radar cannot see over the horizon.
ORBITAL_SITUATIONS: frozenset[str] = frozenset({
    "ORBITING", "ESCAPING", "SUB_ORBITAL", "FLYING",
})


def station_level(contrib) -> int:
    """
    Tracking station level, 1 to 3.

    KSP stores facility upgrades normalised to 0..1, so a three-level building
    reads 0, 0.5, 1. A save with no entry has never upgraded anything.
    """
    scenario = contrib.scenarios.get("ScenarioUpgradeableFacilities")
    if scenario is None:
        return 1
    block = scenario.get_child(TRACKING_STATION)
    if block is None:
        return 1
    try:
        normalised = float(block.get("lvl", "0"))
    except ValueError:
        return 1
    return max(1, min(3, round(normalised * 2) + 1))


def _altitude_of(orbit: Node) -> float | None:
    """Periapsis altitude above Kerbin, or None if it cannot be read."""
    try:
        sma = float(orbit.get("SMA", "0"))
        ecc = float(orbit.get("ECC", "0"))
    except ValueError:
        return None
    if sma <= 0:
        return None
    return sma * (1.0 - ecc) - KERBIN_RADIUS_M


def coverage(level: int) -> tuple[set[str], float, int]:
    """
    (bodies in range, Kerbin altitude ceiling, best tier available).

    A ceiling of 0 or less means no limit.
    """
    if level <= 1:
        return {KERBIN}, LOW_ORBIT_CEILING_M, cat.TIER_DETECTED
    if level == 2:
        return {KERBIN}, 0.0, cat.TIER_DETECTED
    return {KERBIN, MUN, MINMUS}, 0.0, cat.TIER_IDENTIFIED


# REF is a body index, not a measurement: writing it back as 1.0 would be a
# different thing from 1 as far as KSP is concerned.
_ORBIT_FLOATS = ("SMA", "ECC", "INC", "LPE", "LAN", "MNA", "EPH")


def _orbit_dict(orbit: Node) -> dict:
    out: dict = {}
    for key in _ORBIT_FLOATS:
        raw = orbit.get(key, "")
        if raw == "":
            continue
        try:
            out[key] = float(raw)
        except ValueError:
            out[key] = raw
    ref = orbit.get("REF", "")
    if ref != "":
        out["REF"] = ref
    return out


@dataclass(frozen=True)
class Observation:
    """One successful look at one vessel. What was seen, not what is known."""
    target_pid: str
    owner:      str
    tier:       int
    ut:         float
    source:     str
    name:       str
    body:       str
    situation:  str
    orbit:      dict
    size:       str


def sweep(
    observer,
    catalogue: cat.Catalogue,
    vessels: list[Node],
    ut: float,
) -> list[Observation]:
    """
    Run one merge-time sweep for `observer`. Reports what was seen.

    Deliberately does not touch the catalogue. Manoeuvre detection compares
    what was stored against what was just observed, so the observation has
    to be available before it is applied — otherwise the evidence of the
    burn is overwritten by the burn's own detection.
    """
    level = station_level(observer)
    bodies, ceiling, best_tier = coverage(level)
    seen: list[Observation] = []

    for vessel in vessels:
        owner = vessel.get("playerID", "")
        if not owner or owner == observer.player_id:
            continue
        if vessel.get("type", "") in IGNORED_TYPES:
            continue
        if vessel.get("sit", "") not in ORBITAL_SITUATIONS:
            continue

        orbit = vessel.get_child("ORBIT")
        if orbit is None:
            continue
        ref = orbit.get("REF", "")
        if ref not in bodies:
            continue

        tier = best_tier
        if ref == KERBIN:
            altitude = _altitude_of(orbit)
            if altitude is None:
                continue
            if ceiling > 0 and altitude > ceiling:
                continue
            # Level 3 only identifies what is close. Further out it is a blip.
            if best_tier >= cat.TIER_IDENTIFIED and altitude > LOW_ORBIT_CEILING_M:
                tier = cat.TIER_DETECTED
        else:
            # The Mun and Minmus are at the edge of the station's reach.
            tier = cat.TIER_DETECTED

        target_pid = vessel.get("persistentId", "")
        if not target_pid:
            continue

        seen.append(Observation(
            target_pid = target_pid,
            owner      = owner,
            tier       = tier,
            ut         = ut,
            source     = SOURCE,
            name       = vessel.get("name", ""),
            body       = ref,
            situation  = vessel.get("sit", ""),
            orbit      = _orbit_dict(orbit),
            size       = _size_of(vessel),
        ))

    return seen


def apply(catalogue: cat.Catalogue, observations: list[Observation]) -> list[str]:
    """Fold observations into the catalogue. Returns the new contact ids."""
    new_ids: list[str] = []
    for obs in observations:
        _, is_new = catalogue.observe(
            target_pid = obs.target_pid, owner = obs.owner, tier = obs.tier,
            ut = obs.ut, source = obs.source, name = obs.name,
            body = obs.body, situation = obs.situation,
            orbit = obs.orbit, size = obs.size,
        )
        if is_new:
            contact = catalogue.by_target(obs.target_pid)
            if contact is not None:
                new_ids.append(contact.contact_id)
    return new_ids


def _size_of(vessel: Node) -> str:
    """Radar cross-section if the plugin wrote one, else part count."""
    raw = vessel.get("KSPCLUB_RCS", "")
    if raw:
        try:
            return cat.size_class(rcs=float(raw))
        except ValueError:
            pass
    return cat.size_class(part_count=len(vessel.get_children("PART")))
