"""
Fog of war: the catalogue, the tracking station, and what reaches a save.

The projection tests are the important ones. Everything else in the intel
system only decides what the catalogue says; projection decides what KSP is
handed, and a player cannot see what is not in their file.
"""

import json

import pytest

from merger.intel import baseline, projection
from merger.intel.catalogue import (
    Catalogue, Contact, TIER_DETECTED, TIER_IDENTIFIED, TIER_INSPECTED,
    size_class,
)
from merger.merge.visibility import FRIENDLY, Relations
from merger.sfs.parser import Node


# ---------------------------------------------------------------- fixtures

def _orbit(sma=700_000.0, ecc=0.01, ref="1", eph=1000.0):
    o = Node("ORBIT")
    o.set("SMA", repr(sma))
    o.set("ECC", repr(ecc))
    o.set("INC", "0.5")
    o.set("LPE", "90")
    o.set("LAN", "12")
    o.set("MNA", "1.2")
    o.set("EPH", repr(eph))
    o.set("REF", ref)
    return o


def _vessel(name="Tug Bravo", owner="ed", pid="4242", parts=3,
            sit="ORBITING", vtype="Ship", **orbit_kw):
    v = Node("VESSEL")
    v.set("persistentId", pid)
    v.set("name", name)
    v.set("type", vtype)
    v.set("sit", sit)
    v.set("playerID", owner)
    v.set("agencyName", "Ed Aerospace")
    v.set("lastUT", "9999")
    v.children.append(_orbit(**orbit_kw))
    for i in range(parts):
        p = Node("PART")
        p.set("name", f"somepart{i}")
        p.set("uid", str(1000 + i))
        p.set("crew", "Jebediah Kerman")
        r = Node("RESOURCE")
        r.set("name", "LiquidFuel")
        r.set("amount", "180")
        r.set("maxAmount", "180")
        p.children.append(r)
        v.children.append(p)
    v.children.append(Node("FLIGHTPLAN"))
    return v


class _Contrib:
    def __init__(self, player_id, tracking_lvl=None):
        self.player_id = player_id
        self.scenarios = {}
        if tracking_lvl is not None:
            s = Node("SCENARIO")
            s.set("name", "ScenarioUpgradeableFacilities")
            b = Node(baseline.TRACKING_STATION)
            b.set("lvl", str(tracking_lvl))
            s.children.append(b)
            self.scenarios["ScenarioUpgradeableFacilities"] = s


def _sweep_and_apply(contrib, catalogue, vessels, ut):
    """The old one-step sweep, for tests that only care about the outcome."""
    return baseline.apply(catalogue, baseline.sweep(contrib, catalogue, vessels, ut))


def _catalogue_with(tier=TIER_DETECTED, pid="4242", ut=1000.0, owner="ed",
                    name="Tug Bravo", orbit=None):
    c = Catalogue(player="wade")
    c.observe(pid, owner, tier, ut, "trackingstation", name=name,
              body="1", situation="ORBITING",
              orbit=orbit if orbit is not None else {"SMA": 700_000.0, "ECC": 0.01, "REF": "1"})
    return c


# ---------------------------------------------------------------- catalogue

def test_a_new_observation_creates_a_numbered_contact():
    c = Catalogue(player="wade")
    contact, is_new = c.observe("4242", "ed", TIER_DETECTED, 100.0, "radar")
    assert is_new
    assert contact.contact_id == "c-0001"
    assert contact.label == "Contact 1"


def test_contact_numbers_do_not_repeat():
    c = Catalogue(player="wade")
    c.observe("1", "ed", TIER_DETECTED, 100.0, "radar")
    c.observe("2", "ed", TIER_DETECTED, 100.0, "radar")
    assert [x.label for x in c.contacts.values()] == ["Contact 1", "Contact 2"]


def test_observing_the_same_vessel_twice_refreshes_it():
    c = Catalogue(player="wade")
    c.observe("4242", "ed", TIER_DETECTED, 100.0, "radar")
    contact, is_new = c.observe("4242", "ed", TIER_DETECTED, 500.0, "radar")
    assert not is_new
    assert contact.observed_ut == 500.0
    assert len(c.contacts) == 1


def test_tiers_ratchet_up_and_never_down():
    """A radar pass over something you photographed does not un-photograph it."""
    c = Catalogue(player="wade")
    c.observe("4242", "ed", TIER_INSPECTED, 100.0, "camera", name="Tug Bravo")
    contact, _ = c.observe("4242", "ed", TIER_DETECTED, 500.0, "radar")
    assert contact.tier == TIER_INSPECTED
    assert contact.observed_ut == 500.0


def test_an_older_observation_does_not_rewind_the_position():
    c = Catalogue(player="wade")
    c.observe("4242", "ed", TIER_DETECTED, 500.0, "radar", orbit={"SMA": 1.0})
    contact, _ = c.observe("4242", "ed", TIER_DETECTED, 100.0, "radar", orbit={"SMA": 2.0})
    assert contact.observed_ut == 500.0
    assert contact.orbit["SMA"] == 1.0


def test_the_owner_is_not_known_from_a_radar_blip():
    c = Catalogue(player="wade")
    contact, _ = c.observe("4242", "ed", TIER_DETECTED, 100.0, "radar")
    assert not contact.knows_owner()
    assert contact.display_name() == "Contact 1"


def test_identification_reveals_the_owner_and_the_name():
    c = Catalogue(player="wade")
    contact, _ = c.observe("4242", "ed", TIER_IDENTIFIED, 100.0, "optical",
                           name="Tug Bravo")
    assert contact.knows_owner()
    assert contact.display_name() == "Tug Bravo"


def test_a_contact_observed_in_your_future_is_not_yours_yet():
    """Subspace time and observation age must not stack."""
    c = _catalogue_with(ut=5000.0)
    assert c.visible_at(1000.0) == []
    assert len(c.visible_at(9000.0)) == 1


def test_a_catalogue_round_trips_through_json(tmp_path):
    c = _catalogue_with(tier=TIER_IDENTIFIED)
    c.dossiers.append("advRocketry")
    path = tmp_path / "wade.json"
    c.write(path)
    back = Catalogue.load(path)
    assert back.player == "wade"
    assert back.dossiers == ["advRocketry"]
    assert back.contacts["c-0001"].name == "Tug Bravo"
    assert back.next_contact_number == 2


def test_a_missing_catalogue_is_an_empty_one(tmp_path):
    c = Catalogue.load(tmp_path / "nobody.json", "kent")
    assert (c.player, c.contacts) == ("kent", {})


def test_size_class_bands():
    assert size_class(part_count=1) == "S"
    assert size_class(part_count=12) == "M"
    assert size_class(part_count=40) == "L"
    assert size_class(part_count=200) == "XL"
    assert size_class(rcs=1.0) == "S"
    assert size_class(rcs=500.0) == "XL"


# ---------------------------------------------------------------- baseline

@pytest.mark.parametrize("lvl,expected", [(0, 1), (0.5, 2), (1, 3)])
def test_tracking_station_level_is_read_from_the_save(lvl, expected):
    assert baseline.station_level(_Contrib("wade", lvl)) == expected


def test_a_save_without_the_facility_scenario_is_level_one():
    assert baseline.station_level(_Contrib("wade")) == 1


def test_level_one_sees_only_low_kerbin_orbit():
    c = Catalogue(player="wade")
    low  = _vessel(pid="1", sma=700_000.0)     # 100 km
    high = _vessel(pid="2", sma=1_200_000.0)   # 600 km
    _sweep_and_apply(_Contrib("wade", 0), c, [low, high], 1000.0)
    assert {x.target_pid for x in c.contacts.values()} == {"1"}


def test_level_two_sees_all_of_kerbin_orbit():
    c = Catalogue(player="wade")
    high = _vessel(pid="2", sma=1_200_000.0)
    _sweep_and_apply(_Contrib("wade", 0.5), c, [high], 1000.0)
    assert len(c.contacts) == 1
    assert c.contacts["c-0001"].tier == TIER_DETECTED


def test_level_two_cannot_see_the_mun():
    c = Catalogue(player="wade")
    munsat = _vessel(pid="3", ref="2", sma=400_000.0)
    _sweep_and_apply(_Contrib("wade", 0.5), c, [munsat], 1000.0)
    assert c.contacts == {}


def test_level_three_reaches_the_mun_but_only_as_a_blip():
    c = Catalogue(player="wade")
    munsat = _vessel(pid="3", ref="2", sma=400_000.0)
    _sweep_and_apply(_Contrib("wade", 1), c, [munsat], 1000.0)
    assert c.contacts["c-0001"].tier == TIER_DETECTED


def test_level_three_identifies_low_kerbin_orbit():
    c = Catalogue(player="wade")
    low = _vessel(pid="1", sma=700_000.0)
    _sweep_and_apply(_Contrib("wade", 1), c, [low], 1000.0)
    assert c.contacts["c-0001"].tier == TIER_IDENTIFIED
    assert c.contacts["c-0001"].name == "Tug Bravo"


def test_your_own_vessels_are_not_contacts():
    c = Catalogue(player="wade")
    mine = _vessel(pid="1", owner="wade")
    _sweep_and_apply(_Contrib("wade", 1), c, [mine], 1000.0)
    assert c.contacts == {}


def test_debris_and_asteroids_are_not_worth_cataloguing():
    c = Catalogue(player="wade")
    junk = _vessel(pid="1", vtype="Debris")
    rock = _vessel(pid="2", vtype="SpaceObject")
    _sweep_and_apply(_Contrib("wade", 1), c, [junk, rock], 1000.0)
    assert c.contacts == {}


def test_a_ground_radar_cannot_see_a_landed_base():
    """Horizon limited — which is exactly why spy missions have a job."""
    c = Catalogue(player="wade")
    base = _vessel(pid="1", sit="LANDED", vtype="Base")
    _sweep_and_apply(_Contrib("wade", 1), c, [base], 1000.0)
    assert c.contacts == {}


# ---------------------------------------------------------------- projection

def _project(vessels, catalogue, relations=None, ut=5000.0, player="wade"):
    return projection.project(
        player, vessels, catalogue, relations or Relations(), ut,
        known_players={"wade", "kent", "ed"},
    )


def test_your_own_vessels_pass_through_untouched():
    mine = _vessel(owner="wade", pid="1")
    out, _ = _project([mine], Catalogue(player="wade"))
    assert out == [mine]


def test_an_undetected_rival_is_absent_entirely():
    out, warnings = _project([_vessel()], Catalogue(player="wade"))
    assert out == []
    assert any("below the detection threshold" in w for w in warnings)


def test_a_mutual_friend_is_seen_in_full_and_current():
    rel = Relations({"wade": {"ed": FRIENDLY}, "ed": {"wade": FRIENDLY}})
    theirs = _vessel()
    out, _ = _project([theirs], Catalogue(player="wade"), rel)
    assert out == [theirs]


def test_one_way_friendship_does_not_open_their_fleet():
    rel = Relations({"wade": {"ed": FRIENDLY}})
    out, _ = _project([_vessel()], Catalogue(player="wade"), rel)
    assert out == []


def test_unowned_world_objects_are_shared():
    rock = _vessel(owner="", pid="9", vtype="SpaceObject")
    out, _ = _project([rock], Catalogue(player="wade"))
    assert out == [rock]


def test_tier_one_leaves_no_hardware_behind():
    out, _ = _project([_vessel()], _catalogue_with(TIER_DETECTED))
    ghost = out[0]
    assert ghost.get("name") == "Contact 1"
    assert ghost.get("type") == "Unknown"
    assert ghost.get("agencyName") == ""
    parts = ghost.get_children("PART")
    assert len(parts) == 1
    assert parts[0].get("name").startswith("KSPClub.Contact")
    assert parts[0].get("crew") == ""
    assert "somepart0" not in str(parts[0].values)


def test_tier_one_picks_the_part_matching_the_size_class():
    cat = _catalogue_with(TIER_DETECTED)
    cat.contacts["c-0001"].size_class = "XL"
    out, _ = _project([_vessel()], cat)
    assert out[0].get_children("PART")[0].get("name") == "KSPClub.ContactXL"


def test_tier_two_shows_the_craft_but_not_who_or_what_is_aboard():
    out, _ = _project([_vessel()], _catalogue_with(TIER_IDENTIFIED))
    ident = out[0]
    assert ident.get("name") == "Tug Bravo"
    parts = ident.get_children("PART")
    assert len(parts) == 3
    assert all(p.get("crew") == "" for p in parts)
    assert all(r.get("amount") == "0"
               for p in parts for r in p.get_children("RESOURCE"))


def test_tier_two_keeps_the_tanks_so_the_craft_still_reads_as_itself():
    out, _ = _project([_vessel()], _catalogue_with(TIER_IDENTIFIED))
    parts = out[0].get_children("PART")
    assert all(p.get_children("RESOURCE") for p in parts)
    assert all(r.get("maxAmount") == "180"
               for p in parts for r in p.get_children("RESOURCE"))


def test_tier_three_is_the_truth():
    out, _ = _project([_vessel()], _catalogue_with(TIER_INSPECTED))
    inspected = out[0]
    assert inspected.get("name") == "Tug Bravo"
    assert len(inspected.get_children("PART")) == 3
    assert inspected.get_children("PART")[0].get("crew") == "Jebediah Kerman"
    assert all(r.get("amount") == "180"
               for p in inspected.get_children("PART")
               for r in p.get_children("RESOURCE"))


def test_a_contact_is_written_at_the_epoch_it_was_observed():
    """The staleness mechanic in one assertion."""
    cat = _catalogue_with(TIER_IDENTIFIED, ut=1000.0,
                          orbit={"SMA": 700_000.0, "ECC": 0.01, "REF": "1"})
    truth = _vessel(sma=1_500_000.0, eph=5000.0)
    out, _ = _project([truth], cat, ut=5000.0)
    orbit = out[0].get_child("ORBIT")
    assert float(orbit.get("EPH")) == 1000.0
    assert float(orbit.get("SMA")) == 700_000.0
    assert float(out[0].get("lastUT")) == 1000.0


def test_every_contact_is_stamped_for_the_plugin():
    out, _ = _project([_vessel()], _catalogue_with(TIER_IDENTIFIED))
    stamp = out[0].get_child("KSPCLUB_INTEL")
    assert stamp.get("contactId") == "c-0001"
    assert stamp.get("tier") == "2"
    assert stamp.get("source") == "trackingstation"


def test_a_contact_from_your_future_does_not_appear():
    out, _ = _project([_vessel()], _catalogue_with(ut=9000.0), ut=1000.0)
    assert out == []


def test_the_true_vessel_is_never_mutated():
    truth = _vessel()
    _project([truth], _catalogue_with(TIER_DETECTED))
    assert truth.get("name") == "Tug Bravo"
    assert len(truth.get_children("PART")) == 3


# ------------------------------------------------------------ roster scoping

def test_rival_crew_is_dropped_unless_you_can_see_them():
    from merger.merge.kerbals import crew_aboard, roster_for
    from merger.merge.layers import PlayerContribution

    def _kerbal(name, owner):
        k = Node("KERBAL")
        k.set("name", name)
        k.set("playerID", owner)
        return k

    mine   = PlayerContribution(player_id="wade", ut=0.0, game_values=[],
                                parameters=None,
                                kerbals=[_kerbal("Bill Kerman", "wade")])
    shared = [_kerbal("Jebediah Kerman", "ed"), _kerbal("Val Kerman", "ed")]

    everyone = roster_for("wade", [mine], shared)
    assert {k.get("name") for k in everyone} == {
        "Bill Kerman", "Jebediah Kerman", "Val Kerman"}

    scoped = roster_for("wade", [mine], shared, needed_names={"Val Kerman"})
    assert {k.get("name") for k in scoped} == {"Bill Kerman", "Val Kerman"}


def test_crew_aboard_finds_every_referenced_kerbal():
    from merger.merge.kerbals import crew_aboard

    v = Node("VESSEL")
    p = Node("PART")
    p.values.append(["crew", "Jebediah Kerman"])
    p.values.append(["crew", "Val Kerman"])
    v.children.append(p)
    assert crew_aboard([v]) == {"Jebediah Kerman", "Val Kerman"}


def test_crew_aboard_ignores_a_stripped_contact():
    """Tier 1 and 2 nodes carry no crew, so they ask for no Kerbals."""
    from merger.merge.kerbals import crew_aboard

    out, _ = _project([_vessel()], _catalogue_with(TIER_IDENTIFIED))
    assert crew_aboard(out) == set()


# ------------------------------------------------------------ node hygiene

def test_a_tier_one_contact_does_not_name_its_owner():
    out, _ = _project([_vessel()], _catalogue_with(TIER_DETECTED))
    assert out[0].get("playerID") == ""
    assert out[0].get("agencyName") == ""


def test_a_tier_two_contact_does_name_its_owner():
    """Agency is exactly what identification buys you."""
    out, _ = _project([_vessel()], _catalogue_with(TIER_IDENTIFIED))
    assert out[0].get("playerID") == "ed"


def test_the_reference_body_stays_an_integer():
    """REF is a body index. 1.0 is not 1 as far as KSP is concerned."""
    c = Catalogue(player="wade")
    _sweep_and_apply(_Contrib("wade", 1), c, [_vessel(pid="1")], 1000.0)
    assert c.contacts["c-0001"].orbit["REF"] == "1"
    out, _ = _project([_vessel(pid="1")], c)
    assert out[0].get_child("ORBIT").get("REF") == "1"


def test_a_ghost_is_not_read_back_as_real_hardware():
    """
    Contacts return in next week's submission. Claiming one would hand the
    observer a free copy of what they were only watching.
    """
    from merger.merge.layers import extract

    ghost, _ = _project([_vessel()], _catalogue_with(TIER_DETECTED))
    root = Node("ROOT")
    game = Node("GAME")
    fs = Node("FLIGHTSTATE")
    fs.set("UT", "5000")
    fs.children.append(ghost[0])
    mine = _vessel(name="My Probe", owner="wade", pid="7")
    fs.children.append(mine)
    game.children.append(fs)
    root.children.append(game)

    contrib = extract(root, "wade", claim_untagged=True)
    assert [v.get("name") for v in contrib.vessels] == ["My Probe"]


def test_dangling_crew_is_reported():
    from merger.merge.builder import _check_crew_integrity

    root = Node("ROOT")
    game = Node("GAME")
    roster = Node("ROSTER")
    k = Node("KERBAL")
    k.set("name", "Bill Kerman")
    roster.children.append(k)
    fs = Node("FLIGHTSTATE")
    v = Node("VESSEL")
    p = Node("PART")
    p.set("crew", "Jebediah Kerman")
    v.children.append(p)
    fs.children.append(v)
    game.children.extend([roster, fs])
    root.children.append(game)

    messages = _check_crew_integrity({"wade": root})
    assert len(messages) == 1
    assert "Jebediah Kerman" in messages[0]


# ------------------------------------------------------- the ownership ledger

def _flightstate_save(*vessels, ut="5000"):
    root = Node("ROOT")
    game = Node("GAME")
    fs = Node("FLIGHTSTATE")
    fs.set("UT", ut)
    for v in vessels:
        fs.children.append(v)
    game.children.append(fs)
    root.children.append(game)
    return root


def test_a_stamped_ghost_is_skipped():
    from merger.merge.layers import extract

    ghost, _ = _project([_vessel()], _catalogue_with(TIER_DETECTED))
    contrib = extract(_flightstate_save(ghost[0]), "wade", claim_untagged=True)
    assert contrib.vessels == []


def test_a_ghost_with_the_stamp_deleted_becomes_an_orphan():
    """
    The stamp is one line in a text file. The ledger is not in that file.

    This is the attack the ledger exists for: take the contact the merger
    gave you, delete KSPCLUB_INTEL, and resubmit it as your own craft.
    """
    from merger.merge.layers import extract

    ghost, _ = _project([_vessel(pid="4242")], _catalogue_with(TIER_INSPECTED))
    doctored = ghost[0]
    doctored.children.remove(doctored.get_child("KSPCLUB_INTEL"))
    doctored.set("playerID", "wade")          # and claim it outright

    save = _flightstate_save(doctored)
    # the plugin's own list vouches for it too — the ledger still wins
    scenario = Node("SCENARIO")
    scenario.set("name", "KSPClubScenario")
    owned = Node("OWNED_VESSELS")
    owned.values.append(["id", "4242"])
    scenario.children.append(owned)
    save.get_child("GAME").children.append(scenario)

    ledger = {"4242": "ed"}
    contrib = extract(save, "wade", claim_untagged=True, prior_owners=ledger)

    assert contrib.vessels == []
    assert any("Orphan vessel" in w and "belongs to ed" in w
               for w in contrib.warnings)


def test_the_ledger_still_lets_you_keep_your_own_craft():
    from merger.merge.layers import extract

    mine = _vessel(name="My Probe", owner="wade", pid="7")
    contrib = extract(_flightstate_save(mine), "wade",
                      prior_owners={"7": "wade"})
    assert [v.get("name") for v in contrib.vessels] == ["My Probe"]


def test_the_ledger_does_not_block_a_new_launch():
    """A craft built this week is in nobody's ledger yet."""
    from merger.merge.layers import extract

    fresh = _vessel(name="Brand New", owner="wade", pid="999")
    contrib = extract(_flightstate_save(fresh), "wade",
                      prior_owners={"7": "ed"})
    assert [v.get("name") for v in contrib.vessels] == ["Brand New"]


def test_without_a_ledger_nothing_changes():
    """First merge of a world: there is no previous state to check against."""
    from merger.merge.layers import extract

    mine = _vessel(name="My Probe", owner="wade", pid="7")
    contrib = extract(_flightstate_save(mine), "wade")
    assert len(contrib.vessels) == 1


def test_previous_owners_reads_the_universal_state():
    from merger.merge.layers import previous_owners

    universal = _flightstate_save(
        _vessel(name="A", owner="ed", pid="1"),
        _vessel(name="B", owner="kent", pid="2"),
    )
    assert previous_owners(universal) == {"1": "ed", "2": "kent"}
    assert previous_owners(None) == {}


# ------------------------------------------------------------------- plaques

def _flag(owner="kent", pid="5", plaque="project nominal is here",
          placed_by="Kent Kerman"):
    v = Node("VESSEL")
    v.set("persistentId", pid)
    v.set("name", "1st!")
    v.set("type", "Flag")
    v.set("sit", "LANDED")
    v.set("playerID", owner)
    v.set("agencyName", "Project Nominal")
    v.children.append(_orbit())
    part = Node("PART")
    part.set("name", "flag")
    module = Node("MODULE")
    module.set("name", "FlagSite")
    module.set("placedBy", placed_by)
    module.set("PlaqueText", plaque)
    part.children.append(module)
    v.children.append(part)
    return v


def test_a_flag_at_tier_two_keeps_the_flag_and_loses_the_plaque():
    """Reading a plaque means standing in front of it."""
    cat = _catalogue_with(TIER_IDENTIFIED, pid="5", name="1st!")
    out, _ = _project([_flag()], cat)
    module = out[0].get_children("PART")[0].get_children("MODULE")[0]
    assert module.get("PlaqueText") == ""
    assert module.get("placedBy") == ""
    assert module.get("name") == "FlagSite"      # the module itself survives


def test_a_flag_at_tier_three_can_be_read():
    cat = _catalogue_with(TIER_INSPECTED, pid="5", name="1st!")
    out, _ = _project([_flag()], cat)
    module = out[0].get_children("PART")[0].get_children("MODULE")[0]
    assert module.get("PlaqueText") == "project nominal is here"
    assert module.get("placedBy") == "Kent Kerman"


def test_an_undetected_flag_is_absent():
    out, _ = _project([_flag()], Catalogue(player="wade"))
    assert out == []


def test_a_flag_at_tier_one_is_just_a_contact():
    cat = _catalogue_with(TIER_DETECTED, pid="5")
    out, _ = _project([_flag()], cat)
    assert out[0].get("name") == "Contact 1"
    assert out[0].get("playerID") == ""
    assert out[0].get_children("PART")[0].get("name").startswith("KSPClub.Contact")
