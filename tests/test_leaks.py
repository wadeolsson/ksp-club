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
