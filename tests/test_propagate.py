"""
Patched-conic propagation.

Physics first: if the conic arithmetic is wrong, every intelligence claim
built on it is wrong in a way that looks like a rival manoeuvring.
"""

import math

import pytest

from merger.intel.bodies import system
from merger.intel.propagate import (
    Elements, body_state, elements_from_state, mean_anomaly_at, mean_motion,
    propagate, solve_eccentric, solve_hyperbolic, state_vector,
)
from merger.merge.subspace import wrap_angle


SYS = system()
KERBIN = SYS.get("Kerbin")
MUN = SYS.get("Mun")
DAY = 6 * 3600


def _lko(**kw):
    base = dict(sma=700_000.0, ecc=0.05, inc=math.radians(28.5),
                lpe=math.radians(40), lan=math.radians(120),
                mna=0.7, eph=1000.0, body="Kerbin")
    base.update(kw)
    return Elements(**base)


# ------------------------------------------------------------ the data file

def test_the_body_table_derives_spheres_of_influence_correctly():
    """
    The generator checks this too; so does the suite, because the file is
    committed and could be edited by hand.
    """
    for name, expected in (("Kerbin", 84_159_286.0),
                           ("Mun", 2_429_559.1),
                           ("Minmus", 2_247_428.4)):
        body = SYS.get(name)
        parent = SYS.parent_of(body)
        derived = body.orbit["sma"] * (body.mu / parent.mu) ** 0.4
        assert derived == pytest.approx(expected, rel=1e-3)
        assert body.soi == pytest.approx(expected, rel=1e-3)


def test_bodies_are_reachable_by_name_and_by_save_ref():
    assert SYS.get("Mun").name == SYS.get(2).name == SYS.get("2").name == "Mun"


def test_kerbins_atmosphere_top_matches_the_game():
    assert KERBIN.atmosphere_top == 670_000.0
    assert not MUN.has_atmosphere


# -------------------------------------------------------------- Kepler

@pytest.mark.parametrize("ecc", [0.0, 0.1, 0.5, 0.9, 0.99])
@pytest.mark.parametrize("mean", [0.0, 0.5, 2.0, 3.0, -2.0])
def test_kepler_solution_satisfies_keplers_equation(ecc, mean):
    E = solve_eccentric(mean, ecc)
    assert E - ecc * math.sin(E) == pytest.approx(wrap_angle(mean), abs=1e-9)


@pytest.mark.parametrize("ecc", [1.1, 1.5, 3.0])
@pytest.mark.parametrize("mean", [0.1, 1.0, 10.0, -5.0])
def test_hyperbolic_solution_satisfies_its_equation(ecc, mean):
    H = solve_hyperbolic(mean, ecc)
    assert ecc * math.sinh(H) - H == pytest.approx(mean, rel=1e-9, abs=1e-9)


# ------------------------------------------------------- state vectors

def test_elements_survive_a_round_trip_through_a_state_vector():
    el = _lko()
    r, v = state_vector(el, KERBIN.mu, el.eph)
    back = elements_from_state(r, v, KERBIN.mu, el.eph, "Kerbin")
    assert back.sma == pytest.approx(el.sma, rel=1e-9)
    assert back.ecc == pytest.approx(el.ecc, abs=1e-12)
    assert back.inc == pytest.approx(el.inc, abs=1e-12)
    assert wrap_angle(back.lan - el.lan) == pytest.approx(0, abs=1e-12)
    assert wrap_angle(back.lpe - el.lpe) == pytest.approx(0, abs=1e-12)
    assert wrap_angle(back.mna - el.mna) == pytest.approx(0, abs=1e-12)


def test_energy_and_angular_momentum_hold_over_a_month():
    el = _lko()

    def invariants(ut):
        (rx, ry, rz), (vx, vy, vz) = state_vector(el, KERBIN.mu, ut)
        r = math.sqrt(rx*rx + ry*ry + rz*rz)
        v2 = vx*vx + vy*vy + vz*vz
        hx, hy, hz = ry*vz - rz*vy, rz*vx - rx*vz, rx*vy - ry*vx
        return math.sqrt(hx*hx + hy*hy + hz*hz), v2 / 2 - KERBIN.mu / r

    h0, e0 = invariants(el.eph)
    h1, e1 = invariants(el.eph + 30 * DAY)
    assert h1 == pytest.approx(h0, rel=1e-12)
    assert e1 == pytest.approx(e0, rel=1e-12)


def test_one_period_returns_to_the_same_point():
    el = _lko()
    period = 2 * math.pi / mean_motion(el.sma, KERBIN.mu)
    r0, _ = state_vector(el, KERBIN.mu, el.eph)
    r1, _ = state_vector(el, KERBIN.mu, el.eph + period)
    assert math.dist(r0, r1) < 1e-6


def test_propagating_once_beats_propagating_a_thousand_times():
    """
    Why the module refuses to step. Both answers are good here; the direct
    one is the reference, and the gap is the error a season of stepping
    would accumulate.
    """
    el = _lko()
    target = el.eph + 30 * DAY
    direct = propagate(el, target, SYS).elements

    stepped = el
    for i in range(1, 1001):
        stepped = propagate(stepped, el.eph + (target - el.eph) * i / 1000, SYS).elements

    assert abs(wrap_angle(direct.mna - stepped.mna)) < 1e-8
    assert direct.sma == pytest.approx(stepped.sma, rel=1e-9)


def test_propagation_runs_backwards_too():
    """A contact observed after a player's own clock is read in reverse."""
    el = _lko()
    forward = propagate(el, el.eph + 5 * DAY, SYS).elements
    back = propagate(forward, el.eph, SYS).elements
    assert wrap_angle(back.mna - el.mna) == pytest.approx(0, abs=1e-9)


def test_mean_anomaly_is_left_unwrapped_as_ksp_stores_it():
    el = _lko(mna=1252.6869918047707)
    later = mean_anomaly_at(el, KERBIN.mu, el.eph + DAY)
    assert later > 1252.0


# --------------------------------------------------- spheres of influence

def test_a_low_orbit_never_leaves_its_sphere_of_influence():
    result = propagate(_lko(), 1000.0 + 90 * DAY, SYS)
    assert result.transitions == ()
    assert result.body == "Kerbin"
    assert not result.truncated


def _mun_transfer() -> Elements:
    """A real free-return-ish transfer, aimed by solving for the Mun."""
    r0, ra = 700_000.0, float(MUN.orbit["sma"])
    sma = (r0 + ra) / 2
    ecc = (ra - r0) / (ra + r0)
    tof = math.pi / mean_motion(sma, KERBIN.mu)
    mun_n = mean_motion(float(MUN.orbit["sma"]), KERBIN.mu)
    t0 = (math.pi - float(MUN.orbit["mna"])) / mun_n - tof
    while t0 < 0:
        t0 += 2 * math.pi / mun_n
    return Elements(sma=sma, ecc=ecc, inc=0.0, lpe=0.0, lan=0.0,
                    mna=0.0, eph=t0, body="Kerbin")


def test_a_mun_transfer_is_captured():
    el = _mun_transfer()
    result = propagate(el, el.eph + 2 * DAY, SYS)
    kinds = [(t.kind, t.leaving, t.entering) for t in result.transitions]
    assert ("capture", "Kerbin", "Mun") in kinds


def test_a_capture_does_not_bounce_back_and_forth():
    """
    At the instant of a crossing the vessel is exactly on the boundary, and
    a naive search finds the same crossing again at zero elapsed time.
    """
    el = _mun_transfer()
    result = propagate(el, el.eph + 6 * DAY, SYS)
    assert len(result.transitions) <= 3
    assert not result.truncated
    times = [t.ut for t in result.transitions]
    assert times == sorted(times)
    assert len(set(times)) == len(times)


def test_an_escape_trajectory_reaches_the_sun():
    el = Elements(sma=-3_000_000.0, ecc=1.4, inc=0.0, lpe=0.0, lan=0.0,
                  mna=-0.5, eph=0.0, body="Kerbin")
    result = propagate(el, 20 * DAY, SYS)
    assert result.body == "Kerbol"
    assert any(t.entering == "Kerbol" for t in result.transitions)


def test_crossing_into_the_mun_conserves_position():
    """
    The patch is a change of frame, not of place. If the two conics do not
    agree at the boundary, every element after it is wrong.
    """
    el = _mun_transfer()
    result = propagate(el, el.eph + 2 * DAY, SYS)
    crossing = next(t for t in result.transitions if t.kind == "capture")

    before, _ = state_vector(el, KERBIN.mu, crossing.ut)
    mun_at, _ = body_state(MUN, SYS, crossing.ut)
    relative = tuple(a - b for a, b in zip(before, mun_at))

    after = propagate(el, crossing.ut + 1.0, SYS)
    after_vec, _ = state_vector(after.elements, MUN.mu, crossing.ut)

    assert math.dist(relative, after_vec) < 1.0        # metres
    assert math.dist((0, 0, 0), relative) == pytest.approx(MUN.soi, rel=1e-6)


def test_an_unknown_body_is_refused_rather_than_guessed():
    el = _lko(body="Rann")
    result = propagate(el, 2000.0, SYS)
    assert result.truncated
