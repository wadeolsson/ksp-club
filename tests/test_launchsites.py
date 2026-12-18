"""Tests for per-agency launch facilities."""

import pytest

from merger.sfs.parser import parse
from merger.merge import launchsites
from merger.merge.layers import PlayerContribution


PLAYERS = [
    {"id": "wade", "displayName": "Wade", "launchSite": "KSC"},
    {"id": "kent", "displayName": "Kent", "launchSite": "Woomerang_Launch_Site"},
    {"id": "ed",   "displayName": "Ed",   "launchSite": "Desert_Launch_Site"},
]


def _vessel(name, launched_from, lct=1000.0):
    return parse(
        f"VESSEL\n{{\n\tname = {name}\n\tlct = {lct}\n"
        f"\tlaunchedFrom = {launched_from}\n}}\n"
    ).get_child("VESSEL")


def _contrib(player_id, vessels):
    return PlayerContribution(
        player_id=player_id, ut=1000.0, game_values=[], parameters=None,
        vessels=vessels,
    )


# --- site identity -------------------------------------------------------

def test_pad_and_runway_are_both_the_ksc():
    assert launchsites.normalise("LaunchPad") == "KSC"
    assert launchsites.normalise("Runway") == "KSC"
    assert launchsites.normalise("KSC") == "KSC"


def test_unknown_sites_pass_through_so_modded_pads_work():
    assert launchsites.normalise("KK_Cape_Kerbral") == "KK_Cape_Kerbral"


def test_site_labels_are_readable():
    assert launchsites.site_label("Woomerang_Launch_Site") == "Woomerang"
    assert launchsites.site_label("KK_Some_Site") == "KK Some Site"
    assert launchsites.site_label("") == "unknown"


def test_home_sites_skips_unassigned_players():
    homes = launchsites.home_sites(PLAYERS + [{"id": "new"}])
    assert set(homes) == {"wade", "kent", "ed"}
    assert homes["wade"] == "KSC"


def test_owner_of_site_resolves_through_facility_names():
    homes = launchsites.home_sites(PLAYERS)
    assert launchsites.owner_of_site("Runway", homes) == "wade"
    assert launchsites.owner_of_site("Woomerang_Launch_Site", homes) == "kent"
    assert launchsites.owner_of_site("Nowhere", homes) is None


# --- auditing ------------------------------------------------------------

def test_home_launches_are_counted_not_flagged():
    contribs = {"wade": _contrib("wade", [_vessel("Rocket", "LaunchPad")])}
    result = launchsites.audit(contribs, PLAYERS)

    assert result.by_player["wade"] == {"KSC": 1}
    assert result.trespasses == []


def test_launching_from_another_agency_pad_is_flagged():
    contribs = {"kent": _contrib("kent", [_vessel("Borrowed", "LaunchPad")])}
    result = launchsites.audit(contribs, PLAYERS)

    assert result.trespasses == [("kent", "wade", "KSC", "Borrowed")]
    assert any("belongs to wade" in w for w in result.warnings)


def test_vessels_without_a_launch_site_are_ignored():
    contribs = {"wade": _contrib("wade", [_vessel("EVA Bob", "")])}
    result = launchsites.audit(contribs, PLAYERS)
    assert result.by_player == {}


def test_since_ut_limits_the_audit_to_new_launches():
    vessels = [_vessel("Old", "LaunchPad", lct=100), _vessel("New", "LaunchPad", lct=900)]
    contribs = {"wade": _contrib("wade", vessels)}

    result = launchsites.audit(contribs, PLAYERS, since_ut=500)
    assert result.by_player["wade"] == {"KSC": 1}


def test_unassigned_player_is_warned_about():
    contribs = {"newbie": _contrib("newbie", [_vessel("First", "LaunchPad")])}
    result = launchsites.audit(contribs, PLAYERS)
    assert any("no home launch site" in w for w in result.warnings)


def test_no_assignments_at_all_warns_once():
    contribs = {"wade": _contrib("wade", [_vessel("Rocket", "LaunchPad")])}
    result = launchsites.audit(contribs, [{"id": "wade"}])
    assert any("No launch sites assigned" in w for w in result.warnings)


def test_launching_from_an_unowned_site_is_not_a_trespass():
    """A site nobody has been assigned is neutral ground."""
    contribs = {"wade": _contrib("wade", [_vessel("Explorer", "Island_Airfield")])}
    result = launchsites.audit(contribs, PLAYERS)

    assert result.trespasses == []
    assert result.by_player["wade"] == {"Island_Airfield": 1}


def test_debris_does_not_count_as_a_launch():
    """Debris inherits launchedFrom from its parent craft."""
    booster = _vessel("Rocket Debris", "LaunchPad")
    booster.set("type", "Debris")
    contribs = {"wade": _contrib("wade", [_vessel("Rocket", "LaunchPad"), booster])}

    result = launchsites.audit(contribs, PLAYERS)
    assert result.by_player["wade"] == {"KSC": 1}


def test_asteroids_and_flags_do_not_count_as_launches():
    for vtype in ("SpaceObject", "Flag"):
        v = _vessel("Thing", "LaunchPad")
        v.set("type", vtype)
        result = launchsites.audit({"wade": _contrib("wade", [v])}, PLAYERS)
        assert result.by_player == {}, f"{vtype} should not count"


def test_debris_from_a_foreign_pad_is_not_a_trespass():
    d = _vessel("Borrowed Debris", "LaunchPad")
    d.set("type", "Debris")
    result = launchsites.audit({"kent": _contrib("kent", [d])}, PLAYERS)
    assert result.trespasses == []


# --- distribution into rebuilt saves -------------------------------------

def _with_club_scenario(root):
    """Add a KSPClubScenario to a parsed save, as the live plugin would."""
    from merger.sfs.parser import Node

    scenario = Node("SCENARIO")
    scenario.values.append(["name", "KSPClubScenario"])
    root.get_child("GAME").children.append(scenario)
    return root


def test_launch_sites_are_written_into_rebuilt_saves():
    """Every player's game needs the whole pad map, not just their own."""
    from merger.merge.builder import build
    from tests.test_merge import SAVE_WADE, SAVE_ED

    subs = {
        "wade": _with_club_scenario(parse(SAVE_WADE)),
        "ed": _with_club_scenario(parse(SAVE_ED)),
    }
    sites = {"wade": "KSC", "ed": "Desert_Launch_Site"}
    _, rebuilt, _, _ = build(subs, launch_sites=sites)

    for player_id, root in rebuilt.items():
        club = next(
            (s for s in root.get_child("GAME").get_children("SCENARIO")
             if s.get("name") == "KSPClubScenario"),
            None,
        )
        assert club is not None, f"{player_id} lost its KSPClubScenario"

        block = club.get_child("LAUNCH_SITES")
        assert block is not None, f"{player_id} missing LAUNCH_SITES"

        entries = {v for k, v in block.values if k == "site"}
        assert entries == {"wade,KSC", "ed,Desert_Launch_Site"}


def test_no_launch_sites_means_no_block():
    """With nothing assigned the merger must not write an empty block."""
    from merger.merge.builder import build
    from tests.test_merge import SAVE_WADE, SAVE_ED

    subs = {
        "wade": _with_club_scenario(parse(SAVE_WADE)),
        "ed": _with_club_scenario(parse(SAVE_ED)),
    }
    _, rebuilt, _, _ = build(subs, launch_sites={})

    for root in rebuilt.values():
        club = next(
            s for s in root.get_child("GAME").get_children("SCENARIO")
            if s.get("name") == "KSPClubScenario"
        )
        assert club.get_child("LAUNCH_SITES") is None


def test_stale_launch_site_assignments_are_replaced():
    from merger.merge.builder import _inject_launch_sites
    from merger.sfs.parser import Node

    root = Node("ROOT")
    game = Node("GAME")
    scenario = Node("SCENARIO")
    scenario.values.append(["name", "KSPClubScenario"])
    stale = Node("LAUNCH_SITES")
    stale.values.append(["site", "wade,Woomerang_Launch_Site"])
    scenario.children.append(stale)
    game.children.append(scenario)
    root.children.append(game)

    _inject_launch_sites(root, {"wade": "KSC"})

    blocks = [c for c in scenario.children if c.name == "LAUNCH_SITES"]
    assert len(blocks) == 1
    assert [v for k, v in blocks[0].values] == ["wade,KSC"]
