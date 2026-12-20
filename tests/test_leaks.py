"""
The disclosure audit: read the output back and see what it gives away.

This is the test that will keep fog of war honest once Phase 1 lands, so it
tests the auditor itself rather than the merge: if the auditor under-reports,
every later guarantee is worthless.
"""

from merger.merge import leaks
from merger.merge.leaks import KERBAL, NEWS, VESSEL
from merger.merge.visibility import FRIENDLY, OBSERVABLE, PUBLIC, Relations
from merger.sfs.parser import Node


PLAYERS = [{"id": "wade", "agencyName": "Olsson"},
           {"id": "kent", "agencyName": "Kent Industries"},
           {"id": "ed",   "agencyName": "Ed Aerospace"}]


def _save(vessels=(), kerbals=()):
    root = Node("ROOT")
    game = Node("GAME")
    fs = Node("FLIGHTSTATE")
    for name, owner in vessels:
        v = Node("VESSEL")
        v.set("name", name)
        if owner:
            v.set("playerID", owner)
        fs.children.append(v)
    game.children.append(fs)
    roster = Node("ROSTER")
    for name, owner in kerbals:
        k = Node("KERBAL")
        k.set("name", name)
        if owner:
            k.set("playerID", owner)
        roster.children.append(k)
    game.children.append(roster)
    root.children.append(game)
    return root


def _feed(*events):
    return {"week": "2026-12-19", "events": list(events)}


# ---------------------------------------------------------------- vessels

def test_a_rivals_vessel_in_your_save_is_a_leak():
    outputs = {"wade": _save(vessels=[("Mun Lander", "kent")])}
    report = leaks.audit(outputs, PLAYERS)
    assert len(report.leaked) == 1
    e = report.leaked[0]
    assert (e.recipient, e.subject, e.kind, e.detail) == ("wade", "kent", VESSEL, "Mun Lander")


def test_your_own_vessels_are_never_a_leak():
    outputs = {"wade": _save(vessels=[("Probe", "wade")])}
    assert leaks.audit(outputs, PLAYERS).clean


def test_untagged_vessels_are_not_counted():
    """Stock asteroids and pre-plugin craft have no owner to expose."""
    outputs = {"wade": _save(vessels=[("Ast. QRX-882", "")])}
    assert leaks.audit(outputs, PLAYERS).clean


def test_a_vessel_owned_by_a_stranger_is_not_counted():
    """An id that is nobody in players.json is stale data, not a disclosure."""
    outputs = {"wade": _save(vessels=[("Ghost", "someone-who-left")])}
    assert leaks.audit(outputs, PLAYERS).clean


def test_mutual_friends_may_see_each_other():
    outputs = {"wade": _save(vessels=[("Mun Lander", "kent")])}
    rel = Relations({"wade": {"kent": FRIENDLY}, "kent": {"wade": FRIENDLY}})
    report = leaks.audit(outputs, PLAYERS, rel)
    assert report.clean
    assert len(report.permitted) == 1


def test_one_way_friendship_does_not_entitle_you_to_their_fleet():
    """wade likes kent. That is not kent handing over the keys."""
    outputs = {"wade": _save(vessels=[("Mun Lander", "kent")])}
    rel = Relations({"wade": {"kent": FRIENDLY}})
    assert not leaks.audit(outputs, PLAYERS, rel).clean


# ---------------------------------------------------------------- kerbals

def test_a_rivals_kerbal_is_a_leak():
    outputs = {"wade": _save(kerbals=[("Jebediah Kerman", "ed")])}
    report = leaks.audit(outputs, PLAYERS)
    assert [e.kind for e in report.leaked] == [KERBAL]


def test_your_own_crew_is_not_a_leak():
    outputs = {"wade": _save(kerbals=[("Bill Kerman", "wade")])}
    assert leaks.audit(outputs, PLAYERS).clean


# ---------------------------------------------------------------- news

def test_an_observable_event_about_a_rival_is_a_leak():
    feeds = {"wade": _feed({
        "text": "Kent Industries launches Mun Lander!", "visibility": OBSERVABLE,
        "subject": "kent", "player": "kent", "vesselId": "7",
    })}
    report = leaks.audit({}, PLAYERS, feeds=feeds)
    assert [e.kind for e in report.leaked] == [NEWS]


def test_a_public_event_about_a_rival_is_permitted():
    feeds = {"wade": _feed({
        "text": "Kent claims the first Mun landing", "visibility": PUBLIC,
        "player": "kent",
    })}
    report = leaks.audit({}, PLAYERS, feeds=feeds)
    assert report.clean
    assert len(report.permitted) == 1


def test_an_event_the_owner_disclosed_is_permitted():
    feeds = {"wade": _feed({
        "text": "Kent Industries launches Mun Lander!", "visibility": OBSERVABLE,
        "subject": "kent", "player": "kent", "vesselId": "7",
    })}
    rel = Relations({"kent": {"wade": FRIENDLY}})
    assert leaks.audit({}, PLAYERS, rel, feeds).clean


def test_an_event_about_a_vessel_you_observed_is_permitted():
    feeds = {"wade": _feed({
        "text": "Kent Industries launches Mun Lander!", "visibility": OBSERVABLE,
        "subject": "kent", "player": "kent", "vesselId": "7",
    })}
    report = leaks.audit({}, PLAYERS, feeds=feeds, knowledge={"wade": {"7"}})
    assert report.clean


# ---------------------------------------------------------------- reporting

def test_counts_group_by_recipient_subject_and_kind():
    outputs = {"wade": _save(
        vessels=[("A", "kent"), ("B", "kent"), ("C", "ed")],
        kerbals=[("Jeb", "kent")],
    )}
    counts = leaks.audit(outputs, PLAYERS).counts()
    assert counts[("wade", "kent", VESSEL)] == 2
    assert counts[("wade", "ed", VESSEL)] == 1
    assert counts[("wade", "kent", KERBAL)] == 1


def test_by_recipient_groups_every_exposure():
    outputs = {
        "wade": _save(vessels=[("A", "kent")]),
        "kent": _save(vessels=[("B", "wade"), ("C", "ed")]),
    }
    grouped = leaks.audit(outputs, PLAYERS).by_recipient()
    assert len(grouped["wade"]) == 1
    assert len(grouped["kent"]) == 2


def test_a_save_with_no_game_block_is_skipped_not_crashed():
    assert leaks.audit({"wade": Node("ROOT")}, PLAYERS).clean


def test_players_list_is_optional():
    """With no roster, the output keys are the known players."""
    outputs = {"wade": _save(vessels=[("A", "kent")]), "kent": _save()}
    assert len(leaks.audit(outputs).leaked) == 1


# ---------------------------------------------------------- earned contacts

def _contact_vessel(name="Contact 1", owner="kent", tier=1, parts=1,
                    part_name="KSPClub.ContactM", crew="", amount="0",
                    agency=""):
    v = Node("VESSEL")
    v.set("name", name)
    v.set("playerID", owner)
    if agency:
        v.set("agencyName", agency)
    for i in range(parts):
        p = Node("PART")
        p.set("name", part_name)
        if crew:
            p.set("crew", crew)
        r = Node("RESOURCE")
        r.set("name", "LiquidFuel")
        r.set("amount", amount)
        p.children.append(r)
        v.children.append(p)
    stamp = Node("KSPCLUB_INTEL")
    stamp.set("contactId", "c-0001")
    stamp.set("tier", str(tier))
    v.children.append(stamp)
    return v


def _save_with(vessel):
    root = Node("ROOT")
    game = Node("GAME")
    fs = Node("FLIGHTSTATE")
    fs.children.append(vessel)
    game.children.append(fs)
    root.children.append(game)
    return root


def test_a_properly_stripped_contact_is_permitted():
    outputs = {"wade": _save_with(_contact_vessel())}
    report = leaks.audit(outputs, PLAYERS)
    assert report.clean
    assert len(report.permitted) == 1


def test_a_tier_one_contact_carrying_real_parts_is_a_leak():
    outputs = {"wade": _save_with(_contact_vessel(part_name="mk1pod.v2"))}
    report = leaks.audit(outputs, PLAYERS)
    assert "real part" in report.leaked[0].detail


def test_a_tier_one_contact_with_too_many_parts_is_a_leak():
    outputs = {"wade": _save_with(_contact_vessel(parts=4))}
    assert "4 parts" in leaks.audit(outputs, PLAYERS).leaked[0].detail


def test_a_contact_still_carrying_crew_is_a_leak():
    outputs = {"wade": _save_with(
        _contact_vessel(tier=2, part_name="mk1pod.v2", crew="Jebediah Kerman"))}
    assert "crew manifest" in leaks.audit(outputs, PLAYERS).leaked[0].detail


def test_a_contact_still_showing_fuel_levels_is_a_leak():
    outputs = {"wade": _save_with(
        _contact_vessel(tier=2, part_name="mk1pod.v2", amount="180"))}
    assert "LiquidFuel level" in leaks.audit(outputs, PLAYERS).leaked[0].detail


def test_a_tier_one_contact_naming_the_agency_is_a_leak():
    outputs = {"wade": _save_with(_contact_vessel(agency="Kent Industries"))}
    assert "agency name" in leaks.audit(outputs, PLAYERS).leaked[0].detail


def test_a_tier_three_contact_may_carry_everything():
    """You photographed it from two kilometres. You get the whole thing."""
    outputs = {"wade": _save_with(_contact_vessel(
        tier=3, parts=5, part_name="mk1pod.v2",
        crew="Jebediah Kerman", amount="180", agency="Kent Industries"))}
    assert leaks.audit(outputs, PLAYERS).clean


# ------------------------------------------------- flags and scenario blocks

def _secrets():
    return {"kent": {"Mun Lander", "Kent Kerman", "Project Nominal"},
            "ed":   {"Tug Bravo", "Jebediah Kerman"}}


def _save_with_scenario(name, *values):
    root = Node("ROOT")
    game = Node("GAME")
    game.children.append(Node("FLIGHTSTATE"))
    s = Node("SCENARIO")
    s.set("name", name)
    for key, value in values:
        s.set(key, value)
    game.children.append(s)
    root.children.append(game)
    return root


def test_a_contract_naming_a_rival_kerbal_is_a_leak():
    outputs = {"wade": _save_with_scenario(
        "ContractSystem", ("synopsis", "Rescue Kent Kerman from orbit"))}
    report = leaks.audit(outputs, PLAYERS, secrets=_secrets())
    assert [e.kind for e in report.leaked] == [leaks.SCENARIO]
    assert "Kent Kerman" in report.leaked[0].detail
    assert report.leaked[0].subject == "kent"


def test_a_club_scenario_naming_a_rival_craft_is_a_leak():
    outputs = {"wade": _save_with_scenario(
        "KSPClubScenario", ("note", "fuel sold to Mun Lander"))}
    report = leaks.audit(outputs, PLAYERS, secrets=_secrets())
    assert "Mun Lander" in report.leaked[0].detail


def test_an_unscanned_scenario_is_left_alone():
    """ProgressTracking is the player's own history, not a cross-reference."""
    outputs = {"wade": _save_with_scenario(
        "ProgressTracking", ("crews", "Kent Kerman"))}
    assert leaks.audit(outputs, PLAYERS, secrets=_secrets()).clean


def test_your_own_names_are_not_leaks():
    secrets = {"wade": {"Bill Kerman"}, "kent": {"Kent Kerman"}}
    outputs = {"wade": _save_with_scenario(
        "ContractSystem", ("synopsis", "Rescue Bill Kerman"))}
    assert leaks.audit(outputs, PLAYERS, secrets=secrets).clean


def test_a_mutual_friends_names_are_not_leaks():
    rel = Relations({"wade": {"kent": FRIENDLY}, "kent": {"wade": FRIENDLY}})
    outputs = {"wade": _save_with_scenario(
        "ContractSystem", ("synopsis", "Rescue Kent Kerman"))}
    assert leaks.audit(outputs, PLAYERS, rel, secrets=_secrets()).clean


def test_a_name_you_earned_at_tier_two_is_not_a_leak_elsewhere():
    """Identifying a craft is the point of tier 2."""
    root = _save_with_scenario("ContractSystem", ("synopsis", "near Mun Lander"))
    fs = root.get_child("GAME").get_child("FLIGHTSTATE")
    contact = _contact_vessel(name="Mun Lander", tier=2, part_name="mk1pod.v2")
    fs.children.append(contact)
    assert leaks.audit({"wade": root}, PLAYERS, secrets=_secrets()).clean


def test_a_flag_whose_plaque_names_a_rival_is_a_leak():
    root = Node("ROOT")
    game = Node("GAME")
    fs = Node("FLIGHTSTATE")
    flag = Node("VESSEL")
    flag.set("name", "1st!")
    flag.set("type", "Flag")
    part = Node("PART")
    module = Node("MODULE")
    module.set("name", "FlagSite")
    module.set("PlaqueText", "Project Nominal was here")
    part.children.append(module)
    flag.children.append(part)
    fs.children.append(flag)
    game.children.append(fs)
    root.children.append(game)

    report = leaks.audit({"wade": root}, PLAYERS, secrets=_secrets())
    assert any(e.kind == leaks.FLAG for e in report.leaked)


def test_a_contact_whose_plaque_survived_is_a_leak():
    v = _contact_vessel(tier=2, part_name="mk1pod.v2")
    module = Node("MODULE")
    module.set("name", "FlagSite")
    module.set("placedBy", "Kent Kerman")
    v.get_children("PART")[0].children.append(module)
    report = leaks.audit({"wade": _save_with(v)}, PLAYERS)
    assert "plaque" in report.leaked[0].detail


def test_short_tokens_are_not_hunted():
    """'Bob' would match half the save. A token has to be distinctive."""
    secrets = {"kent": {"Bob"}}
    outputs = {"wade": _save_with_scenario("ContractSystem", ("x", "Bobcat"))}
    assert leaks.audit(outputs, PLAYERS, secrets=secrets).clean


def test_a_renamed_kerbal_is_not_reported_as_its_rivals():
    """
    When two players both have a "Kent Kerman", the merger renames one to
    "Kent Kerman (ed)". A raw substring search then finds Kent's secret
    inside Ed's own Kerbal and reports a leak that is not there — and only
    from the second merge on, because the renamed form reaches the audit
    after one round trip.
    """
    ed = Node("ROOT")
    game = Node("GAME")
    ed.children.append(game)
    scenario = Node("SCENARIO")
    scenario.values.append(("name", "KSPClubScenario"))
    owned = Node("OWNED_KERBALS")
    owned.values.append(("name", "Kent Kerman (ed)"))
    scenario.children.append(owned)
    game.children.append(scenario)

    secrets = {"kent": {"Kent Kerman"}, "ed": {"Kent Kerman (ed)"}}
    report = leaks.audit({"ed": ed}, secrets=secrets)
    assert report.clean, [str(e) for e in report.leaked]


def test_masking_does_not_hide_a_real_mention():
    """
    The narrow fix has to stay narrow: owning a longer name that contains a
    rival's must not buy silence about the rival's own.
    """
    ed = Node("ROOT")
    game = Node("GAME")
    ed.children.append(game)
    scenario = Node("SCENARIO")
    scenario.values.append(("name", "KSPClubScenario"))
    note = Node("OWNED_KERBALS")
    note.values.append(("name", "Hermes II"))          # Ed's own
    note.values.append(("name", "Hermes"))             # Kent's, leaked
    scenario.children.append(note)
    game.children.append(scenario)

    secrets = {"kent": {"Hermes"}, "ed": {"Hermes II"}}
    report = leaks.audit({"ed": ed}, secrets=secrets)
    assert not report.clean
    assert any("Hermes" in e.detail for e in report.leaked)
