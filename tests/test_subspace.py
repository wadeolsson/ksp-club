"""Tests for per-player subspaces (merger/merge/subspace.py)."""

import pytest

from merger.sfs.parser import parse
from merger.merge import subspace


# ---------------------------------------------------------------------------
# resolve()
# ---------------------------------------------------------------------------

UTS = {"wade": 1000.0, "kent": 5000.0, "ed": 9000.0}


def test_free_is_the_default():
    subs, warnings = subspace.resolve(UTS)
    assert [s.target_ut for s in subs.values()] == [1000.0, 5000.0, 9000.0]
    assert all(s.advanced == 0 for s in subs.values())
    assert warnings == []


def test_leading_jumps_to_max():
    subs, _ = subspace.resolve(UTS, {"wade": {"sync": "leading"}})
    assert subs["wade"].target_ut == 9000.0
    assert subs["kent"].target_ut == 5000.0


def test_sync_to_named_player():
    subs, _ = subspace.resolve(UTS, {"wade": {"sync": "kent"}})
    assert subs["wade"].target_ut == 5000.0


def test_sync_backward_is_refused():
    subs, warnings = subspace.resolve(UTS, {"ed": {"sync": "wade"}})
    assert subs["ed"].target_ut == 9000.0          # unchanged
    assert any("time only moves forward" in w for w in warnings)


def test_unknown_sync_target_warns_and_falls_back():
    subs, warnings = subspace.resolve(UTS, {"wade": {"sync": "nobody"}})
    assert subs["wade"].target_ut == 1000.0
    assert any("not a player who submitted" in w for w in warnings)


def test_max_advance_caps_the_jump():
    subs, _ = subspace.resolve(
        UTS, {"wade": {"sync": "leading", "maxAdvance": 2000}}
    )
    assert subs["wade"].target_ut == 3000.0
    assert "capped" in subs["wade"].note


def test_max_advance_does_not_hold_back_a_shorter_jump():
    subs, _ = subspace.resolve(
        UTS, {"wade": {"sync": "kent", "maxAdvance": 99999}}
    )
    assert subs["wade"].target_ut == 5000.0


def test_mutual_sync_converges_on_the_leader():
    """Two players syncing to each other both end up at the later clock."""
    subs, _ = subspace.resolve(
        {"wade": 1000.0, "kent": 5000.0},
        {"wade": {"sync": "kent"}, "kent": {"sync": "wade"}},
    )
    assert subs["wade"].target_ut == subs["kent"].target_ut == 5000.0


def test_empty_input():
    subs, warnings = subspace.resolve({})
    assert subs == {} and warnings == []


# ---------------------------------------------------------------------------
# project_vessels()
# ---------------------------------------------------------------------------

def _vessel(name, lct, eph, sma=700000.0, sit="ORBITING"):
    return parse(
        f"""VESSEL
{{
\tname = {name}
\tsit = {sit}
\tlct = {lct}
\tpersistentId = 1
\tORBIT
\t{{
\t\tSMA = {sma}
\t\tECC = 0.0
\t\tMNA = 0.0
\t\tEPH = {eph}
\t\tREF = 1
\t}}
}}
"""
    ).get_child("VESSEL")


def test_not_yet_launched_vessels_are_omitted():
    vessels = [_vessel("Old", lct=100, eph=100), _vessel("Future", lct=5000, eph=5000)]
    projected, warnings = subspace.project_vessels(vessels, target_ut=1000.0)

    assert [v.get("name") for v in projected] == ["Old"]
    assert any("not yet launched" in w for w in warnings)


def test_projection_sets_epoch_to_target():
    vessels = [_vessel("Station", lct=0, eph=500)]
    projected, _ = subspace.project_vessels(vessels, target_ut=3000.0)
    assert float(projected[0].get_child("ORBIT").get("EPH")) == pytest.approx(3000.0)


def test_backward_projection_warns_but_still_works():
    vessels = [_vessel("Station", lct=0, eph=5000)]
    projected, warnings = subspace.project_vessels(vessels, target_ut=1000.0)

    assert float(projected[0].get_child("ORBIT").get("EPH")) == pytest.approx(1000.0)
    assert any("projected backward" in w for w in warnings)


def test_projection_is_reversible_for_on_rails_orbits():
    """Forward then back to the original epoch returns the original anomaly."""
    original = _vessel("Station", lct=0, eph=1000)
    start_mna = float(original.get_child("ORBIT").get("MNA"))

    ahead, _ = subspace.project_vessels([original], target_ut=9000.0)
    back, _ = subspace.project_vessels(ahead, target_ut=1000.0)

    assert float(back[0].get_child("ORBIT").get("MNA")) == pytest.approx(start_mna, abs=1e-6)


def test_projection_does_not_mutate_the_source():
    original = _vessel("Station", lct=0, eph=1000)
    subspace.project_vessels([original], target_ut=9000.0)
    assert float(original.get_child("ORBIT").get("EPH")) == pytest.approx(1000.0)


def test_landed_vessels_are_passed_through_unchanged():
    landed = _vessel("Base", lct=0, eph=1000, sit="LANDED")
    projected, _ = subspace.project_vessels([landed], target_ut=9000.0)
    assert float(projected[0].get_child("ORBIT").get("EPH")) == pytest.approx(1000.0)


def test_vessel_without_lct_is_kept():
    v = parse("VESSEL\n{\n\tname = Nolct\n\tsit = LANDED\n}\n").get_child("VESSEL")
    projected, _ = subspace.project_vessels([v], target_ut=1000.0)
    assert len(projected) == 1


# ---------------------------------------------------------------------------
# Natural objects and the visibility horizon
# ---------------------------------------------------------------------------

def _asteroid(name, lct, eph):
    v = _vessel(name, lct=lct, eph=eph)
    v.set("type", "SpaceObject")
    return v


def test_asteroids_are_not_subject_to_the_launch_rule():
    """Asteroids aren't built by anyone — lct is their spawn time, not a launch."""
    vessels = [_asteroid("Ast. XEX-351", lct=900000, eph=900000)]
    projected, warnings = subspace.project_vessels(vessels, target_ut=1000.0)

    assert [v.get("name") for v in projected] == ["Ast. XEX-351"]
    assert not any("not yet launched" in w for w in warnings)


def test_asteroids_do_not_trigger_the_backward_warning():
    vessels = [_asteroid("Ast. TQQ-101", lct=0, eph=5_000_000)]
    _, warnings = subspace.project_vessels(vessels, target_ut=1000.0)
    assert not any("projected backward" in w for w in warnings)


def test_horizon_all_keeps_future_craft_visible():
    vessels = [_vessel("Old", lct=100, eph=100), _vessel("Future", lct=5000, eph=5000)]
    projected, warnings = subspace.project_vessels(
        vessels, target_ut=1000.0, horizon=subspace.HORIZON_ALL
    )

    assert sorted(v.get("name") for v in projected) == ["Future", "Old"]
    assert not any("not yet launched" in w for w in warnings)


def test_horizon_strict_is_the_default():
    vessels = [_vessel("Future", lct=5000, eph=5000)]
    projected, _ = subspace.project_vessels(vessels, target_ut=1000.0)
    assert projected == []


def test_bad_horizon_falls_back_to_strict_with_a_warning():
    subs, warnings = subspace.resolve({"wade": 1000.0}, {"wade": {"horizon": "wat"}})
    assert subs["wade"].horizon == subspace.HORIZON_STRICT
    assert any("unknown horizon" in w for w in warnings)


# ------------------------------------------------------------ angle wrapping

import math

from merger.merge.subspace import angle_difference, wrap_angle


def test_wrap_leaves_an_angle_already_in_range():
    assert wrap_angle(0.5) == pytest.approx(0.5)
    assert wrap_angle(-0.5) == pytest.approx(-0.5)


def test_wrap_folds_a_full_turn_away():
    assert wrap_angle(2 * math.pi + 0.25) == pytest.approx(0.25)
    assert wrap_angle(-2 * math.pi - 0.25) == pytest.approx(-0.25)


def test_wrap_handles_the_values_real_saves_actually_hold():
    """The club's universal state has a mean anomaly of 1252.7 radians."""
    folded = wrap_angle(1252.6869918047707)
    assert -math.pi <= folded <= math.pi
    remainder = (1252.6869918047707 - folded) % (2 * math.pi)
    assert min(remainder, 2 * math.pi - remainder) < 1e-9


def test_wrap_is_idempotent():
    for value in (0.0, 3.0, -3.0, 1252.687, -47.2):
        assert wrap_angle(wrap_angle(value)) == pytest.approx(wrap_angle(value))


def test_the_boundary_stays_in_range():
    for value in (math.pi, -math.pi, 3 * math.pi):
        assert -math.pi <= wrap_angle(value) <= math.pi


def test_difference_across_the_wrap_is_small():
    """
    The whole point: these two are the same direction, and a plain
    subtraction would call them six radians apart.
    """
    assert angle_difference(0.01, 2 * math.pi + 0.01) == pytest.approx(0.0, abs=1e-9)
    assert abs(angle_difference(0.05, -0.05)) == pytest.approx(0.1)
    assert abs(angle_difference(-0.05, 0.05)) == pytest.approx(0.1)


def test_difference_is_signed_and_antisymmetric():
    assert angle_difference(1.0, 0.5) == pytest.approx(0.5)
    assert angle_difference(0.5, 1.0) == pytest.approx(-0.5)


def test_difference_never_exceeds_pi():
    for a, b in ((0.0, math.pi - 0.01), (5.0, -5.0), (1252.687, 0.0)):
        assert abs(angle_difference(a, b)) <= math.pi + 1e-12


def test_a_real_burn_is_still_visible_through_the_wrap():
    """Wrapping must not hide a manoeuvre, only the bookkeeping."""
    before = 1252.6869918047707
    after  = before + 0.4
    assert abs(angle_difference(after, before)) == pytest.approx(0.4)
