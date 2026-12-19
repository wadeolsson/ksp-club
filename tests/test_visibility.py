"""
Per-recipient news: who is entitled to hear what.

These guard the first half of Phase 0. If they pass but the feed still leaks,
the leak is in what news.py classifies, not in who the filter lets through.
"""

import pytest

from merger.merge import visibility
from merger.merge.visibility import (
    FRIENDLY, HOSTILE, NEUTRAL, OBSERVABLE, PUBLIC, Relations,
)
from merger.sfs.parser import Node


# ---------------------------------------------------------------- fixtures

class _Contrib:
    """The slice of PlayerContribution that Relations actually reads."""
    def __init__(self, player_id, stances=None, scenario=True):
        self.player_id = player_id
        self.scenarios = {}
        if scenario:
            node = Node("SCENARIO")
            node.set("name", "KSPClubScenario")
            if stances is not None:
                block = Node("DECLARED_RELATIONS")
                for target, stance in stances.items():
                    block.values.append([target, stance])
                node.children.append(block)
            self.scenarios["KSPClubScenario"] = node


def _event(text="something", subject="ed", visible=OBSERVABLE, vessel_id="42"):
    e = {"player": subject, "agency": "Agency", "text": text, "visibility": visible}
    if visible == OBSERVABLE:
        e["subject"] = subject
        e["vesselId"] = vessel_id
    return e


def _news(*events):
    return {"week": "2026-12-19", "events": list(events)}


# ---------------------------------------------------------------- Relations

def test_absent_relation_is_neutral():
    rel = Relations()
    assert rel.stance("wade", "ed") == NEUTRAL
    assert not rel.discloses_to("wade", "ed")


def test_everyone_is_friendly_with_themselves():
    assert Relations().stance("wade", "wade") == FRIENDLY


def test_relations_read_from_contributions():
    rel = Relations.from_contributions([
        _Contrib("wade", {"ed": FRIENDLY, "kent": HOSTILE}),
        _Contrib("ed", {"wade": NEUTRAL}),
    ])
    assert rel.stance("wade", "ed") == FRIENDLY
    assert rel.stance("wade", "kent") == HOSTILE
    assert rel.stance("ed", "wade") == NEUTRAL


def test_contribution_without_the_block_is_neutral():
    rel = Relations.from_contributions([_Contrib("wade"), _Contrib("ed", scenario=False)])
    assert rel.stance("wade", "ed") == NEUTRAL
    assert not rel


def test_garbage_stance_is_ignored_rather_than_trusted():
    rel = Relations.from_contributions([_Contrib("wade", {"ed": "Besties"})])
    assert rel.stance("wade", "ed") == NEUTRAL


def test_self_declared_stance_is_dropped():
    rel = Relations.from_contributions([_Contrib("wade", {"wade": HOSTILE})])
    assert rel.stance("wade", "wade") == FRIENDLY


def test_disclosure_is_one_way():
    """Declaring friendship shares your own news. It does not take theirs."""
    rel = Relations({"wade": {"ed": FRIENDLY}})
    assert rel.discloses_to("wade", "ed")
    assert not rel.discloses_to("ed", "wade")
    assert not rel.mutually_friendly("wade", "ed")


def test_mutual_friendship_needs_both_sides():
    rel = Relations({"wade": {"ed": FRIENDLY}, "ed": {"wade": FRIENDLY}})
    assert rel.mutually_friendly("wade", "ed")


# ---------------------------------------------------------------- can_hear

def test_public_events_reach_everyone():
    ev = _event(visible=PUBLIC)
    assert visibility.can_hear(ev, "kent", Relations())


def test_you_always_hear_about_your_own_programme():
    assert visibility.can_hear(_event(subject="ed"), "ed", Relations())


def test_a_neutral_rival_hears_nothing():
    assert not visibility.can_hear(_event(subject="ed"), "wade", Relations())


def test_a_hostile_rival_hears_nothing():
    rel = Relations({"ed": {"wade": HOSTILE}})
    assert not visibility.can_hear(_event(subject="ed"), "wade", rel)


def test_the_owner_decides_who_hears():
    rel = Relations({"ed": {"wade": FRIENDLY}})
    assert visibility.can_hear(_event(subject="ed"), "wade", rel)


def test_declaring_friendship_does_not_let_you_eavesdrop():
    """wade likes ed; that does not entitle wade to ed's launches."""
    rel = Relations({"wade": {"ed": FRIENDLY}})
    assert not visibility.can_hear(_event(subject="ed"), "wade", rel)


def test_observing_the_vessel_grants_the_news():
    """Phase 1 hook: no point withholding what they can already see."""
    rel = Relations()
    knowledge = {"wade": {"42"}}
    assert visibility.can_hear(_event(subject="ed", vessel_id="42"), "wade", rel, knowledge)


def test_observing_a_different_vessel_grants_nothing():
    knowledge = {"wade": {"99"}}
    assert not visibility.can_hear(
        _event(subject="ed", vessel_id="42"), "wade", Relations(), knowledge
    )


def test_an_unclassified_event_fails_open():
    """An event with no visibility is a club announcement, not a secret."""
    assert visibility.can_hear({"text": "hello"}, "wade", Relations())


def test_an_observable_event_with_no_subject_fails_open():
    ev = {"text": "hello", "visibility": OBSERVABLE}
    assert visibility.can_hear(ev, "wade", Relations())


# ---------------------------------------------------------------- feeds

def test_split_gives_each_player_their_own_view():
    news = _news(
        _event("ed launches", subject="ed"),
        _event("wade launches", subject="wade"),
        _event("Kent claims the first Mun landing", visible=PUBLIC),
    )
    rel = Relations({"ed": {"kent": FRIENDLY}})
    feeds = visibility.split_news(news, ["wade", "ed", "kent"], rel)

    assert [e["text"] for e in feeds["wade"]["events"]] == [
        "wade launches", "Kent claims the first Mun landing"]
    assert [e["text"] for e in feeds["ed"]["events"]] == [
        "ed launches", "Kent claims the first Mun landing"]
    assert [e["text"] for e in feeds["kent"]["events"]] == [
        "ed launches", "Kent claims the first Mun landing"]


def test_public_feed_drops_every_observable_event():
    news = _news(
        _event("ed launches", subject="ed"),
        _event("Kent claims the first Mun landing", visible=PUBLIC),
    )
    public = visibility.public_news(news)
    assert [e["text"] for e in public["events"]] == ["Kent claims the first Mun landing"]


def test_filtering_preserves_the_week_and_copies_events():
    news = _news(_event(visible=PUBLIC))
    out = visibility.filter_news(news, "wade", Relations())
    assert out["week"] == "2026-12-19"
    out["events"][0]["text"] = "mutated"
    assert news["events"][0]["text"] == "something"
