"""
Launch facilities — one home site per agency.

Each agency is assigned a launch site in players.json. Launching from your own
site is free. Launching from someone else's is a paid service: the plugin
records a TX of kind "launch" and the merger settles it like any other payment.

Why this is more than flavour: stock launch sites sit at different latitudes,
and latitude changes the physics. An equatorial pad hands you free rotational
velocity toward an equatorial or interplanetary orbit; a high-latitude pad makes
polar and high-inclination launches cheap and equatorial ones expensive. Give
each agency a different pad and they specialise without any rule saying so —
and launch services become something genuinely worth buying.

Site names are KSP's internal identifiers, the same strings that land in a
save's ``launchedFrom`` field. The plugin discovers what is actually available
at runtime from ``PSystemSetup.Instance.LaunchSites``, so Making History and
Kerbal Konstructs sites work without changes here.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from merger.sfs.parser import Node
from merger.merge.layers import PlayerContribution


# The KSC's pad and runway are two facilities of one site. A player assigned
# "KSC" may use either.
SITE_GROUPS: dict[str, set[str]] = {
    "KSC": {"LaunchPad", "Runway"},
}

# Vessel types that are not launches in their own right. Debris inherits
# launchedFrom from the craft it fell off, and natural objects are not launched
# at all, so counting either would badly overstate a pad's traffic.
NOT_A_LAUNCH = {"Debris", "SpaceObject", "Flag", "EVA"}

# Site identifier -> how it reads in a report. Anything not listed is shown
# as-is, so unknown and modded sites still work.
SITE_LABELS: dict[str, str] = {
    "KSC": "Kerbal Space Center",
    "LaunchPad": "KSC Launch Pad",
    "Runway": "KSC Runway",
    "Woomerang_Launch_Site": "Woomerang",
    "Desert_Launch_Site": "Desert Launch Site",
    "Desert_Airfield": "Desert Airfield",
    "Island_Airfield": "Island Airfield",
}


@dataclass
class LaunchAudit:
    """What the merge found out about who launched from where."""

    # player_id -> {site identifier: how many launches}
    by_player: dict[str, dict[str, int]] = field(default_factory=dict)
    # launches from a site belonging to another agency
    trespasses: list[tuple[str, str, str, str]] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def site_label(site: str) -> str:
    """Human-readable name for a site identifier."""
    if not site:
        return "unknown"
    return SITE_LABELS.get(site, site.replace("_", " "))


def normalise(site: str) -> str:
    """
    Collapse a facility name onto the site that owns it.

    'LaunchPad' and 'Runway' are both the KSC, so a player whose home site is
    'KSC' is entitled to either.
    """
    if not site:
        return ""
    for group, members in SITE_GROUPS.items():
        if site == group or site in members:
            return group
    return site


def home_sites(players: list[dict]) -> dict[str, str]:
    """{player_id: their assigned home site}, skipping anyone unassigned."""
    return {
        p["id"]: normalise(p["launchSite"])
        for p in players
        if p.get("launchSite")
    }


def owner_of_site(site: str, homes: dict[str, str]) -> str | None:
    """Which player owns this site, if any."""
    target = normalise(site)
    for player_id, home in homes.items():
        if home == target:
            return player_id
    return None


def audit(
    contributions: dict[str, PlayerContribution],
    players: list[dict],
    since_ut: float = 0.0,
) -> LaunchAudit:
    """
    Record where each agency launched from, and flag launches from a pad that
    belongs to someone else.

    Only vessels created after ``since_ut`` are considered, so a given launch is
    reported once rather than at every merge for the rest of time.
    """
    result = LaunchAudit()
    homes = home_sites(players)

    if not homes:
        result.warnings.append(
            "No launch sites assigned. Give each agency one with: "
            "ksp-club sites --set <player> --site <site>"
        )

    for player_id, contrib in contributions.items():
        counts: dict[str, int] = {}
        home = homes.get(player_id)

        for vessel in contrib.vessels:
            if vessel.get("type", "") in NOT_A_LAUNCH:
                continue
            if not _launched_after(vessel, since_ut):
                continue

            raw = (vessel.get("launchedFrom") or "").strip()
            if not raw:
                continue  # EVA'd Kerbals, asteroids, pre-plugin craft

            site = normalise(raw)
            counts[site] = counts.get(site, 0) + 1

            if home and site != home:
                owner = owner_of_site(site, homes)
                if owner and owner != player_id:
                    result.trespasses.append(
                        (player_id, owner, site, vessel.get("name", "?"))
                    )

        if counts:
            result.by_player[player_id] = counts

    for player_id, owner, site, vessel_name in result.trespasses:
        result.warnings.append(
            f"{player_id} launched '{vessel_name}' from {site_label(site)}, "
            f"which belongs to {owner}. Expected a launch-services fee — none "
            "was recorded. Is the plugin up to date?"
        )

    for player_id in contributions:
        if player_id not in homes:
            result.warnings.append(
                f"{player_id} has no home launch site assigned."
            )

    return result


def _launched_after(vessel: Node, since_ut: float) -> bool:
    """True if this vessel came into being after since_ut."""
    if since_ut <= 0:
        return True
    raw = vessel.get("lct")
    if raw is None:
        return True
    try:
        return float(raw) > since_ut
    except ValueError:
        return True
