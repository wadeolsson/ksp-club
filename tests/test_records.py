"""
Hall of fame: reading KSP's own milestone tracking and awarding firsts.

The rule under test throughout is that a claim is permanent. Subspaces mean
players sit at different universe times, so a slower agency will eventually
pass the UT at which a record was set — and must not take the plaque.
"""

import json

import pytest

from merger.sfs.parser import Node
from merger.merge.layers import PlayerContribution
from merger.merge import records


def _progress(entries):
    """
    Build a ProgressTracking scenario.

    entries: {"ReachedSpace": ("completed", 100.0),
              "Mun": {"Landing": ("completedManned", 500.0)}}
    """
    scenario = Node("SCENARIO")
    scenario.values.append(["name", "ProgressTracking"])
    progress = Node("Progress")

    for name, spec in entries.items():
        node = Node(name)
        if isinstance(spec, dict):
            for sub_name, (key, when) in spec.items():
                sub = Node(sub_name)
                sub.values.append([key, repr(when)])
                node.children.append(sub)
        else:
            key, when = spec
            node.values.append([key, repr(when)])
        progress.children.append(node)

    scenario.children.append(progress)
    return scenario


def _contrib(player_id, entries):
    c = PlayerContribution(
        player_id=player_id, ut=0.0, game_values=[], parameters=None,
    )
    c.scenarios["ProgressTracking"] = _progress(entries)
    return c


# --- reading ------------------------------------------------------------

def test_reads_a_top_level_milestone():
    c = _contrib("wade", {"ReachedSpace": ("completed", 3746.4)})
    assert records.read_achievements(c) == pytest.approx({"ReachedSpace": 3746.4})


def test_reads_a_per_body_milestone():
    c = _contrib("kent", {"Mun": {"Landing": ("completed", 265400.0)}})
    assert records.read_achievements(c) == pytest.approx({"Mun/Landing": 265400.0})


@pytest.mark.parametrize("key", ["completedManned", "completed", "reached"])
def test_accepts_every_completion_key_ksp_uses(key):
    """Which key appears depends on whether a crew or a probe did it."""
    c = _contrib("ed", {"Mun": {"Landing": (key, 1234.0)}})
    assert records.read_achievements(c) == pytest.approx({"Mun/Landing": 1234.0})


def test_uncurated_milestones_are_ignored():
    """KSP records plenty that is not an achievement."""
    c = _contrib("wade", {"Kerbin": {"SurfaceEVA": ("completed", 10.0)}})
    assert records.read_achievements(c) == {}


def test_missing_scenario_is_not_an_error():
    c = PlayerContribution("wade", 0.0, [], None)
    assert records.read_achievements(c) == {}


def test_unparseable_timestamp_is_skipped():
    c = _contrib("wade", {"ReachedSpace": ("completed", 0)})
    c.scenarios["ProgressTracking"].get_child("Progress") \
        .get_child("ReachedSpace").set("completed", "not-a-number")
    assert records.read_achievements(c) == {}


# --- awarding -----------------------------------------------------------

def test_first_merge_awards_the_quickest_programme():
    """No claim order to go on within one merge, so programme time decides."""
    contribs = {
        "wade": _contrib("wade", {"Mun": {"Landing": ("completed", 900.0)}}),
        "kent": _contrib("kent", {"Mun": {"Landing": ("completed", 500.0)}}),
    }
    hof = records.HallOfFame()
    lines = records.update(hof, contribs, "2026-12-19")

    assert hof.claims["Mun/Landing"].player == "kent"
    assert hof.claims["Mun/Landing"].program_ut == pytest.approx(500.0)
    assert any("First Mun landing" in l and "kent" in l for l in lines)


def test_a_claim_is_never_reassigned():
    """The whole point: a later, quicker programme does not take the plaque."""
    hof = records.HallOfFame()
    records.update(
        hof, {"ed": _contrib("ed", {"Mun": {"Landing": ("completed", 900.0)}})},
        "2026-12-19",
    )
    assert hof.claims["Mun/Landing"].player == "ed"

    # Wade now reports having done it far sooner in his own programme.
    lines = records.update(
        hof, {"wade": _contrib("wade", {"Mun": {"Landing": ("completed", 100.0)}})},
        "2026-12-26",
    )

    assert hof.claims["Mun/Landing"].player == "ed"
    assert lines == []


def test_re_merging_awards_nothing_new():
    contribs = {"kent": _contrib("kent", {"Mun": {"Landing": ("completed", 500.0)}})}
    hof = records.HallOfFame()

    assert records.update(hof, contribs, "2026-12-19") != []
    assert records.update(hof, contribs, "2026-12-26") == []


def test_chasers_are_recorded_for_comparison():
    hof = records.HallOfFame()
    records.update(
        hof, {"kent": _contrib("kent", {"Mun": {"Landing": ("completed", 500.0)}})},
        "2026-12-19",
    )
    records.update(
        hof, {"ed": _contrib("ed", {"Mun": {"Landing": ("completed", 900.0)}})},
        "2026-12-26",
    )

    fastest = hof.fastest("Mun/Landing")
    assert fastest == [("kent", 500.0), ("ed", 900.0)]


def test_a_chasers_time_is_not_overwritten_later():
    """Their programme time for that feat happened once and does not change."""
    hof = records.HallOfFame()
    records.update(hof, {"kent": _contrib("kent", {"Mun": {"Landing": ("completed", 500.0)}})}, "d1")
    records.update(hof, {"ed": _contrib("ed", {"Mun": {"Landing": ("completed", 900.0)}})}, "d2")
    records.update(hof, {"ed": _contrib("ed", {"Mun": {"Landing": ("completed", 950.0)}})}, "d3")

    assert hof.also_reached["Mun/Landing"]["ed"] == pytest.approx(900.0)


def test_announcements_follow_programme_order():
    contribs = {
        "kent": _contrib("kent", {
            "ReachedSpace": ("completed", 100.0),
            "Mun": {"Landing": ("completed", 500.0)},
            "Duna": {"Landing": ("completed", 9000.0)},
        }),
    }
    hof = records.HallOfFame()
    lines = records.update(hof, contribs, "2026-12-19")

    assert [l.split(" —")[0] for l in lines] == [
        "First flight to space", "First Mun landing", "First Duna landing",
    ]


# --- scoring ------------------------------------------------------------

def test_points_and_standings():
    hof = records.HallOfFame()
    records.update(hof, {
        "kent": _contrib("kent", {"Mun": {"Landing": ("completed", 500.0)}}),
        "wade": _contrib("wade", {"ReachedSpace": ("completed", 100.0)}),
    }, "2026-12-19")

    assert hof.points_for("kent") == records.points("Mun/Landing")
    assert hof.points_for("wade") == records.points("ReachedSpace")

    standings = hof.standings(["wade", "kent", "ed"])
    assert [row[0] for row in standings] == ["kent", "wade", "ed"]
    assert standings[-1] == ("ed", 0, 0)


def test_harder_milestones_are_worth_more():
    assert records.points("Tylo/Landing") > records.points("Mun/Landing")
    assert records.points("Mun/Landing") > records.points("FirstLaunch")


def test_every_milestone_has_a_name_and_a_score():
    for key, name, pts in records.MILESTONES:
        assert name and pts > 0, key
        assert records.display_name(key) == name


def test_milestone_keys_are_unique():
    keys = [key for key, _, _ in records.MILESTONES]
    assert len(keys) == len(set(keys))


# --- persistence --------------------------------------------------------

def test_round_trip(tmp_path):
    hof = records.HallOfFame()
    records.update(hof, {
        "kent": _contrib("kent", {"Mun": {"Landing": ("completed", 500.0)}}),
    }, "2026-12-19")
    records.update(hof, {
        "ed": _contrib("ed", {"Mun": {"Landing": ("completed", 900.0)}}),
    }, "2026-12-26")

    path = tmp_path / "records" / "halloffame.json"
    hof.write(path)
    loaded = records.HallOfFame.load(path)

    assert loaded.claims["Mun/Landing"].player == "kent"
    assert loaded.claims["Mun/Landing"].claimed_on == "2026-12-19"
    assert loaded.claims["Mun/Landing"].program_ut == pytest.approx(500.0)
    assert loaded.also_reached["Mun/Landing"]["ed"] == pytest.approx(900.0)


def test_missing_file_loads_empty(tmp_path):
    hof = records.HallOfFame.load(tmp_path / "nope.json")
    assert hof.claims == {}


def test_corrupt_file_does_not_crash_the_merge(tmp_path):
    """Losing the hall of fame must not stop saves being merged."""
    path = tmp_path / "halloffame.json"
    path.write_text("{ this is not json")
    assert records.HallOfFame.load(path).claims == {}


def test_claim_without_a_player_is_discarded(tmp_path):
    path = tmp_path / "halloffame.json"
    path.write_text(json.dumps({"claims": {"Mun/Landing": {"claimedOn": "x"}}}))
    assert records.HallOfFame.load(path).claims == {}


def test_written_file_is_ordered_by_programme_progression(tmp_path):
    hof = records.HallOfFame()
    records.update(hof, {"kent": _contrib("kent", {
        "Duna": {"Landing": ("completed", 9000.0)},
        "ReachedSpace": ("completed", 100.0),
    })}, "2026-12-19")

    path = tmp_path / "halloffame.json"
    hof.write(path)
    written = json.loads(path.read_text())

    assert list(written["claims"]) == ["ReachedSpace", "Duna/Landing"]


# --- formatting ---------------------------------------------------------

@pytest.mark.parametrize("ut,expected", [
    (40.66, "41s"), (3600, "1.0h"), (21600, "day 1"), (265400, "day 12"),
])
def test_compact_time_labels(ut, expected):
    assert records.format_program_time(ut) == expected


def test_phrases_read_as_sentences():
    assert records.describe_program_time(40.66) == "41 seconds in"
    assert records.describe_program_time(265400) == "on day 12"
