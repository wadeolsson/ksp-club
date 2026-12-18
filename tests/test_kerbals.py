"""
Kerbal roster scoping and the end of the renaming ratchet.

The old scheme pooled every player's whole roster into one dict and handed the
result to everybody, so each player accumulated everyone else's Astronaut
Complex applicants. Worse, renaming appended a counter to whatever name
arrived, and since each merge reads the previous merge's output, suffixes
compounded every week: Kerman -> Kerman1 -> Kerman11 -> Kerman111.
"""

import pytest

from merger.sfs.parser import Node
from merger.merge.layers import PlayerContribution
from merger.merge.kerbals import (
    merge_kerbals, roster_for, prune_ratcheted_applicants, _unique_name,
)


def _kerbal(name, player_id=None, kerbal_type="Crew"):
    k = Node("KERBAL")
    k.values = [["name", name], ["type", kerbal_type]]
    if player_id:
        k.values.append(["playerID", player_id])
    return k


def _contrib(player_id, kerbals):
    return PlayerContribution(
        player_id=player_id, ut=100.0, game_values=[], parameters=None,
        kerbals=kerbals,
    )


# --- what gets shared ----------------------------------------------------

def test_only_crew_is_shared():
    c = _contrib("ed", [
        _kerbal("Bob Kerman", "ed", "Crew"),
        _kerbal("Phoebe Kerman", "ed", "Applicant"),
        _kerbal("Stranded Kerman", "ed", "Unowned"),
    ])
    shared, _ = merge_kerbals([c], [])

    assert [k.get("name") for k in shared] == ["Bob Kerman"]


def test_applicants_stay_with_their_owner():
    """The thing that was making rosters grow without bound."""
    wade = _contrib("wade", [_kerbal("Phoebe Kerman", "wade", "Applicant")])
    ed = _contrib("ed", [_kerbal("Phoebe Kerman", "ed", "Applicant")])
    contribs = [wade, ed]
    shared, warnings = merge_kerbals(contribs, [])

    # No sharing, so no collision, so no rename.
    assert shared == []
    assert warnings == []

    # Each still has their own.
    assert [k.get("name") for k in roster_for("wade", contribs, shared)] \
        == ["Phoebe Kerman"]
    assert [k.get("name") for k in roster_for("ed", contribs, shared)] \
        == ["Phoebe Kerman"]


def test_roster_for_gives_own_kerbals_plus_others_crew():
    wade = _contrib("wade", [
        _kerbal("Wade Kerman", "wade", "Crew"),
        _kerbal("Applicant A", "wade", "Applicant"),
    ])
    ed = _contrib("ed", [
        _kerbal("Ed Kerman", "ed", "Crew"),
        _kerbal("Applicant B", "ed", "Applicant"),
    ])
    contribs = [wade, ed]
    shared, _ = merge_kerbals(contribs, [])

    names = [k.get("name") for k in roster_for("wade", contribs, shared)]
    assert "Wade Kerman" in names        # own crew
    assert "Applicant A" in names        # own applicant
    assert "Ed Kerman" in names          # other player's crew, needed for vessels
    assert "Applicant B" not in names    # other player's applicant: not his business


def test_stock_kerbals_reach_every_roster():
    contribs = [_contrib("wade", [_kerbal("Wade Kerman", "wade", "Crew")])]
    shared, _ = merge_kerbals(contribs, [_kerbal("Jebediah Kerman")])

    names = [k.get("name") for k in roster_for("wade", contribs, shared)]
    assert "Jebediah Kerman" in names


def test_roster_for_unknown_player_is_just_the_shared_set():
    contribs = [_contrib("wade", [_kerbal("Wade Kerman", "wade", "Crew")])]
    shared, _ = merge_kerbals(contribs, [])
    assert [k.get("name") for k in roster_for("nobody", contribs, shared)] \
        == ["Wade Kerman"]


def test_no_duplicate_entries_in_a_roster():
    contribs = [_contrib("wade", [_kerbal("Wade Kerman", "wade", "Crew")])]
    shared, _ = merge_kerbals(contribs, [])
    names = [k.get("name") for k in roster_for("wade", contribs, shared)]
    assert len(names) == len(set(names))


# --- the ratchet ---------------------------------------------------------

def test_renaming_is_idempotent():
    """Re-merging an already-renamed Kerbal must not rename it again."""
    wade = _contrib("wade", [_kerbal("Lucky Kerman", "wade", "Crew")])
    ed = _contrib("ed", [_kerbal("Lucky Kerman", "ed", "Crew")])

    shared, warnings = merge_kerbals([wade, ed], [])
    renamed = sorted(k.get("name") for k in shared)
    assert renamed == ["Lucky Kerman", "Lucky Kerman (ed)"]
    assert len(warnings) == 1

    # Feed the result back in, as the next merge would.
    wade2 = _contrib("wade", [_kerbal("Lucky Kerman", "wade", "Crew")])
    ed2 = _contrib("ed", [_kerbal("Lucky Kerman (ed)", "ed", "Crew")])
    shared2, warnings2 = merge_kerbals([wade2, ed2], [])

    assert sorted(k.get("name") for k in shared2) == renamed
    assert warnings2 == []


def test_repeated_merges_never_grow_the_name():
    """The actual regression: ten merges must not produce 'Kerman1111111111'."""
    names = ["Lucky Kerman", "Lucky Kerman"]
    for _ in range(10):
        contribs = [
            _contrib("wade", [_kerbal(names[0], "wade", "Crew")]),
            _contrib("ed", [_kerbal(names[1], "ed", "Crew")]),
        ]
        shared, _ = merge_kerbals(contribs, [])
        names = sorted(k.get("name") for k in shared)

    assert names == ["Lucky Kerman", "Lucky Kerman (ed)"]


def test_unique_name_is_stable_for_its_owner():
    assert _unique_name("Bob Kerman", {}, "kent") == "Bob Kerman (kent)"
    assert _unique_name("Bob Kerman (kent)", {}, "kent") == "Bob Kerman (kent)"


def test_unique_name_falls_back_to_a_counter():
    existing = {"Bob Kerman (kent)": object()}
    assert _unique_name("Bob Kerman", existing, "kent") == "Bob Kerman (kent 2)"


# --- cleaning up existing damage ----------------------------------------

def test_prune_removes_ratcheted_applicant_duplicates():
    c = _contrib("ed", [
        _kerbal("Phoebe Kerman", "ed", "Applicant"),
        _kerbal("Phoebe Kerman1", "ed", "Applicant"),
        _kerbal("Phoebe Kerman11", "ed", "Applicant"),
        _kerbal("Phoebe Kerman2", "ed", "Applicant"),
    ])
    messages = prune_ratcheted_applicants([c])

    assert [k.get("name") for k in c.kerbals] == ["Phoebe Kerman"]
    assert any("removed 3 duplicate applicant" in m for m in messages)


def test_prune_keeps_an_applicant_whose_base_is_absent():
    """Not every trailing digit is damage."""
    c = _contrib("ed", [_kerbal("Phoebe Kerman7", "ed", "Applicant")])
    prune_ratcheted_applicants([c])
    assert [k.get("name") for k in c.kerbals] == ["Phoebe Kerman7"]


def test_prune_never_touches_crew_or_contract_kerbals():
    """Their names are referenced by vessels and contracts elsewhere in the save."""
    c = _contrib("ed", [
        _kerbal("Bob Kerman", "ed", "Crew"),
        _kerbal("Bob Kerman1", "ed", "Crew"),
        _kerbal("Stranded Kerman", "ed", "Unowned"),
        _kerbal("Stranded Kerman1", "ed", "Unowned"),
    ])
    messages = prune_ratcheted_applicants([c])

    assert len(c.kerbals) == 4
    assert messages == []


def test_prune_is_quiet_when_there_is_nothing_to_do():
    c = _contrib("wade", [_kerbal("Wade Kerman", "wade", "Crew")])
    assert prune_ratcheted_applicants([c]) == []


# --- the mechanism behind the ratchet -----------------------------------
#
# OWNED_KERBALS keys on name. A rename left a stale entry pointing at a name
# another player still held, so the next merge claimed *their* Kerbal, which
# collided, which renamed again: (ed) -> (ed 2) -> (ed 3), forever.

def _save_with_owned(player_id, kerbals, owned_names):
    """A parsed save holding a KSPClubScenario with an OWNED_KERBALS list."""
    root = Node("ROOT")
    game = Node("GAME")

    flightstate = Node("FLIGHTSTATE")
    flightstate.values.append(["UT", "1000.0"])
    game.children.append(flightstate)

    roster = Node("ROSTER")
    roster.children = list(kerbals)
    game.children.append(roster)

    scenario = Node("SCENARIO")
    scenario.values.append(["name", "KSPClubScenario"])
    block = Node("OWNED_KERBALS")
    for name in owned_names:
        block.values.append(["name", name])
    scenario.children.append(block)
    game.children.append(scenario)

    root.children.append(game)
    return root


def test_explicit_player_id_beats_the_owned_name_list():
    """ed's stale OWNED_KERBALS entry must not claim kent's Kerbal."""
    from merger.merge.layers import extract

    save = _save_with_owned(
        "ed",
        [
            _kerbal("Kent Kerman", "kent", "Crew"),      # kent's, explicitly
            _kerbal("Kent Kerman (ed)", "ed", "Crew"),   # ed's, after a rename
        ],
        owned_names=["Kent Kerman", "Kent Kerman (ed)"],  # stale entry included
    )

    contrib = extract(save, "ed", claim_untagged=False)
    owned = [k.get("name") for k in contrib.kerbals]

    assert owned == ["Kent Kerman (ed)"]
    assert "Kent Kerman" not in owned


def test_rename_updates_the_owned_name_list():
    """Otherwise the reference dangles and the ratchet starts again."""
    kerbal = _kerbal("Lucky Kerman", "ed", "Crew")
    save = _save_with_owned("ed", [kerbal], owned_names=["Lucky Kerman"])

    from merger.merge.layers import extract
    ed = extract(save, "ed", claim_untagged=False)
    wade = _contrib("wade", [_kerbal("Lucky Kerman", "wade", "Crew")])

    merge_kerbals([wade, ed], [])

    block = ed.scenarios["KSPClubScenario"].get_child("OWNED_KERBALS")
    assert [v for _, v in block.values] == ["Lucky Kerman (ed)"]


def test_untagged_kerbals_are_still_claimable():
    """The playerID guard must not break pre-plugin saves."""
    from merger.merge.layers import extract

    save = _save_with_owned("ed", [_kerbal("Nameless Kerman")], owned_names=[])
    contrib = extract(save, "ed", claim_untagged=True)

    assert [k.get("name") for k in contrib.kerbals] == ["Nameless Kerman"]
