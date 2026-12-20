"""
The delta-v estimator, checked the only way it can be: apply a known
impulse, then ask what impulse was applied.
"""

import math

import pytest

from merger.intel import deltav
from merger.intel.bodies import system
from merger.intel.propagate import Elements, state_vector, elements_from_state


SYS = system()
KERBIN = SYS.find("Kerbin")
MUN = SYS.find("Mun")
MU = KERBIN.mu


def _elements(sma=800_000.0, ecc=0.01, inc=10.0, lpe=60.0, lan=40.0,
              mna=1.0, body="Kerbin"):
    return Elements(sma=sma, ecc=ecc, inc=math.radians(inc),
                    lpe=math.radians(lpe), lan=math.radians(lan),
                    mna=mna, eph=0.0, body=body)


def _basis(r, v, h):
    def unit(a):
        n = math.sqrt(sum(c * c for c in a))
        return tuple(c / n for c in a)
    return {"prograde": unit(v), "normal": unit(h), "radial": unit(r)}


def _apply(el, mu, ut, magnitude, direction="prograde"):
    """Burn `magnitude` m/s and return the resulting orbit."""
    r, v = state_vector(el, mu, ut)
    h = (r[1] * v[2] - r[2] * v[1],
         r[2] * v[0] - r[0] * v[2],
         r[0] * v[1] - r[1] * v[0])
    axis = _basis(r, v, h)[direction]
    burned = tuple(a + b * magnitude for a, b in zip(v, axis))
    return elements_from_state(r, burned, mu, ut, el.body)


def _period(el, mu):
    return 2.0 * math.pi * math.sqrt(el.sma ** 3 / mu)


# ------------------------------------------------------- recovering a burn

@pytest.mark.parametrize("magnitude", [0.01, 0.1, 1.0, 10.0, 100.0, 1000.0])
@pytest.mark.parametrize("direction", ["prograde", "normal", "radial"])
def test_a_known_impulse_comes_back_out(magnitude, direction):
    """Six orders of magnitude, three axes, to within a tenth of a percent."""
    el = _elements()
    after = _apply(el, MU, _period(el, MU) * 0.3, magnitude, direction)
    estimate = deltav.estimate(el, after, MU)
    assert estimate is not None
    assert estimate.exact
    assert estimate.delta_v == pytest.approx(magnitude, rel=1e-3)


@pytest.mark.parametrize("fraction", [0.0, 0.1, 0.25, 0.5, 0.75, 0.9])
def test_where_in_the_orbit_it_happened_does_not_change_the_answer(fraction):
    """
    The whole point of comparing h and e rather than position: the estimate
    must not depend on when the burn was, because that is the one thing the
    observer does not know.
    """
    el = _elements(sma=2_000_000.0, ecc=0.4, inc=20.0)
    after = _apply(el, MU, _period(el, MU) * fraction, 5.0)
    estimate = deltav.estimate(el, after, MU)
    assert estimate is not None
    assert estimate.delta_v == pytest.approx(5.0, rel=1e-4)


@pytest.mark.parametrize("el", [
    _elements(ecc=0.0, inc=0.0),            # circular equatorial
    _elements(ecc=0.0, inc=28.5),           # circular inclined
    _elements(sma=2_000_000.0, ecc=0.6, inc=0.0),    # eccentric equatorial
    _elements(sma=5_000_000.0, ecc=0.8, inc=179.9),  # retrograde
], ids=["circular-equatorial", "circular-inclined",
        "eccentric-equatorial", "retrograde"])
def test_the_degenerate_geometries_are_not_degenerate_here(el):
    """
    Classical elements cannot describe these orbits unambiguously, which is
    why the element comparison has to combine angles. The angular momentum
    and eccentricity vectors have no such trouble — including at inclination
    pi, which is where every Mun arrival lives in the Mun's own frame.
    """
    after = _apply(el, MU, _period(el, MU) * 0.3, 1.0)
    estimate = deltav.estimate(el, after, MU)
    assert estimate is not None
    assert estimate.delta_v == pytest.approx(1.0, rel=1e-3)


def test_it_works_around_other_bodies():
    el = _elements(sma=500_000.0, ecc=0.2, body="Mun")
    after = _apply(el, MUN.mu, _period(el, MUN.mu) * 0.4, 12.0)
    estimate = deltav.estimate(el, after, MUN.mu)
    assert estimate is not None
    assert estimate.delta_v == pytest.approx(12.0, rel=1e-4)


# ---------------------------------------------------------- what it cannot

def test_an_unchanged_orbit_costs_nothing():
    el = _elements()
    estimate = deltav.estimate(el, el, MU)
    assert estimate is not None
    assert estimate.delta_v == pytest.approx(0.0, abs=1e-9)


def test_a_pure_phase_shift_costs_nothing_and_that_is_correct():
    """
    Same orbit, different place along it. No single impulse does that — but
    the minimum delta-v that explains it really is zero in the limit, because
    an arbitrarily small period change left running for long enough produces
    any phase offset you like, and a second arbitrarily small burn undoes it.
    Over a week-long observation gap "arbitrarily small" is very small
    indeed, so the honest price is nothing, and nothing is below any floor.

    This is why mean anomaly is left out of the fit, and it is a real limit:
    a perfectly executed phasing manoeuvre that restores the original orbit
    is invisible to this. Everything else a player actually does changes the
    shape.
    """
    el = _elements()
    moved = Elements(**{**el.__dict__, "mna": el.mna + math.radians(30)})
    estimate = deltav.estimate(el, moved, MU)
    assert estimate is not None
    assert estimate.delta_v == pytest.approx(0.0, abs=1e-9)


def test_it_prefers_the_cheaper_of_two_explanations():
    """
    Two orbits generally cross twice and either crossing explains the
    change, at different prices. A plane change made at a high, slow part of
    an eccentric orbit is far cheaper than the same change made down near
    periapsis; the estimate must find the cheap one, because reporting the
    expensive one would overstate what the target spent.
    """
    # mna = 0 puts the epoch at periapsis, so half a period later is
    # exactly apoapsis.
    el = _elements(sma=4_000_000.0, ecc=0.7, inc=15.0, mna=0.0)
    period = _period(el, MU)
    at_apoapsis = _apply(el, MU, period * 0.5, 20.0, "normal")

    estimate = deltav.estimate(el, at_apoapsis, MU)
    assert estimate is not None
    assert estimate.delta_v == pytest.approx(20.0, rel=1e-3)

    # The same plane change bought at periapsis costs much more, so an
    # estimator that picked the wrong crossing would be obviously high.
    r, v = state_vector(el, MU, 0.0)
    speed_peri = math.sqrt(sum(c * c for c in v))
    r, v = state_vector(el, MU, period * 0.5)
    speed_apo = math.sqrt(sum(c * c for c in v))
    assert speed_peri > 4 * speed_apo


def test_two_burns_do_not_fit_and_say_so():
    """
    A fit that will not close is flagged inexact rather than quietly passed
    off as a measurement.

    Note what this test does *not* assert: that the answer is below what was
    really spent. For an exact fit the number is the cheapest impulse that
    explains the change, but once no single impulse fits, the best-effort
    figure can land either side of the true total — here two 60 m/s burns
    come back as 122. It is the right order of magnitude and it is marked
    as not trustworthy, which is all it should claim.
    """
    el = _elements(sma=2_000_000.0, ecc=0.3, inc=20.0)
    period = _period(el, MU)
    once = _apply(el, MU, period * 0.2, 60.0, "prograde")
    twice = _apply(once, MU, period * 0.7, 60.0, "normal")

    estimate = deltav.estimate(el, twice, MU)
    assert estimate is not None
    assert not estimate.exact
    assert 20.0 < estimate.delta_v < 200.0
