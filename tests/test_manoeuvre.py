"""
Manoeuvre and identity detection.

The measurements the club actually cares about — how often a coasting vessel
is wrongly flagged, and how small a burn gets noticed — are at the bottom,
written as tests so they cannot quietly regress.

Tolerances here are PROVISIONAL: synthetic orbits, not recorded save pairs.
"""

import math

import pytest

from merger.intel import manoeuvre as man
from merger.intel.bodies import system
from merger.intel.catalogue import Catalogue, TIER_IDENTIFIED
from merger.intel.propagate import (
    Elements, elements_from_state, mean_motion, propagate, state_vector,
)
from merger.sfs.parser import Node


SYS = system()
KERBIN = SYS.get("Kerbin")
MUN = SYS.get("Mun")
DAY = 6 * 3600


def _elements(**kw) -> Elements:
    base = dict(sma=800_000.0, ecc=0.05, inc=math.radians(28.5),
                lpe=math.radians(40), lan=math.radians(120),
                mna=0.7, eph=0.0, body="Kerbin")
    base.update(kw)
    return Elements(**base)


def _as_orbit(el: Elements) -> dict:
    return el.to_dict()


def _contact(el: Elements, ut: float = 0.0, body: str = "Kerbin") -> "man.cat.Contact":
    cat = Catalogue(player="wade")
    contact, _ = cat.observe("4242", "ed", TIER_IDENTIFIED, ut, "trackingstation",
                             name="Tug Bravo", body=body,
                             orbit=_as_orbit(el))
    return contact


def _burn(el: Elements, mu: float, ut: float, dv: tuple[float, float, float]) -> Elements:
    """Apply an impulse and return the resulting elements."""
    r, v = state_vector(el, mu, ut)
    return elements_from_state(r, tuple(a + b for a, b in zip(v, dv)), mu, ut, el.body)


def _prograde_burn(el: Elements, mu: float, ut: float, dv: float) -> Elements:
    _, v = state_vector(el, mu, ut)
    speed = math.sqrt(sum(c * c for c in v))
    return _burn(el, mu, ut, tuple(c / speed * dv for c in v))


# ------------------------------------------------------------------ coasting

def test_a_coasting_vessel_is_not_flagged():
    el = _elements()
    contact = _contact(el)
    later = propagate(el, 9 * DAY, SYS).elements
    assert man.check_contact(contact, _as_orbit(later), "Kerbin", 9 * DAY, SYS) is None


def test_an_observation_at_the_same_time_says_nothing():
    el = _elements()
    assert man.check_contact(_contact(el), _as_orbit(el), "Kerbin", 0.0, SYS) is None


def test_an_unwrapped_mean_anomaly_is_not_a_burn():
    """
    The failure this whole module was most likely to have. KSP winds mean
    anomaly past 2*pi and leaves it there; subtracting directly reports a
    burn on everything that has been in orbit a while.
    """
    el = _elements(mna=1252.6869918047707)
    contact = _contact(el)
    later = propagate(el, 20 * DAY, SYS).elements
    assert later.mna > 1252.0
    assert man.check_contact(contact, _as_orbit(later), "Kerbin", 20 * DAY, SYS) is None


# --------------------------------------------------------------------- burns

def test_a_prograde_burn_is_detected():
    el = _elements()
    contact = _contact(el)
    burned = _prograde_burn(propagate(el, 2 * DAY, SYS).elements,
                            KERBIN.mu, 2 * DAY, 25.0)
    seen = propagate(burned, 5 * DAY, SYS).elements
    event = man.check_contact(contact, _as_orbit(seen), "Kerbin", 5 * DAY, SYS)
    assert event is not None
    assert event.kind == man.BURNED
    assert "SMA" in event.elements


def test_the_window_is_the_whole_gap_between_looks():
    """
    Without a burn log the merger cannot say when, only between when and
    when. Claiming more than that would be inventing intelligence.
    """
    el = _elements()
    contact = _contact(el, ut=1000.0)
    burned = _prograde_burn(propagate(el, 3 * DAY, SYS).elements,
                            KERBIN.mu, 3 * DAY, 50.0)
    seen = propagate(burned, 9 * DAY, SYS).elements
    event = man.check_contact(contact, _as_orbit(seen), "Kerbin", 9 * DAY, SYS)
    assert event.window == (1000.0, 9 * DAY)


def test_a_plane_change_is_detected():
    el = _elements()
    contact = _contact(el)
    at = propagate(el, DAY, SYS).elements
    _, v = state_vector(at, KERBIN.mu, DAY)
    normal = (0.0, 0.0, 40.0)
    burned = _burn(at, KERBIN.mu, DAY, normal)
    seen = propagate(burned, 4 * DAY, SYS).elements
    event = man.check_contact(contact, _as_orbit(seen), "Kerbin", 4 * DAY, SYS)
    assert event is not None and "INC" in event.elements


def test_leaving_for_the_mun_is_reported_as_a_manoeuvre():
    """The reference body changed and the propagated path did not predict it."""
    el = _elements()
    contact = _contact(el)
    mun_orbit = Elements(sma=400_000.0, ecc=0.01, inc=0.1, lpe=0.2, lan=0.3,
                         mna=1.0, eph=5 * DAY, body="Mun")
    event = man.check_contact(contact, _as_orbit(mun_orbit), "Mun", 5 * DAY, SYS)
    assert event is not None
    assert event.kind == man.BURNED
    assert event.elements == ("REF",)
    assert "found at Mun" in event.detail


def test_a_predicted_soi_crossing_is_not_a_manoeuvre():
    """
    The hard case. A vessel already on a transfer arrives at the Mun with no
    burn at all, and a merger that cannot propagate across the boundary
    would call that the most dramatic manoeuvre of the season.
    """
    r0, ra = 700_000.0, float(MUN.orbit["sma"])
    sma = (r0 + ra) / 2
    ecc = (ra - r0) / (ra + r0)
    tof = math.pi / mean_motion(sma, KERBIN.mu)
    mun_n = mean_motion(float(MUN.orbit["sma"]), KERBIN.mu)
    t0 = (math.pi - float(MUN.orbit["mna"])) / mun_n - tof
    while t0 < 0:
        t0 += 2 * math.pi / mun_n

    transfer = Elements(sma=sma, ecc=ecc, inc=0.0, lpe=0.0, lan=0.0,
                        mna=0.0, eph=t0, body="Kerbin")
    contact = _contact(transfer, ut=t0)

    arrival = t0 + tof * 1.02
    truth = propagate(transfer, arrival, SYS)
    assert truth.body == "Mun"              # it really did cross

    event = man.check_contact(contact, _as_orbit(truth.elements), "Mun",
                              arrival, SYS)
    assert event is None


# ---------------------------------------------------------------- atmosphere

def test_a_decaying_orbit_is_not_called_a_burn():
    low = _elements(sma=660_000.0, ecc=0.001)      # periapsis inside the air
    contact = _contact(low)
    decayed = propagate(low, 5 * DAY, SYS).elements
    decayed = Elements(**{**decayed.__dict__, "sma": 655_000.0})
    event = man.check_contact(contact, _as_orbit(decayed), "Kerbin", 5 * DAY, SYS)
    assert event is not None
    assert event.kind == man.DECAYING


def test_an_airless_body_has_no_decay_excuse():
    """There is nothing to rub against at the Mun, so a change is a choice."""
    low = Elements(sma=210_000.0, ecc=0.001, inc=0.1, lpe=0.0, lan=0.0,
                   mna=0.0, eph=0.0, body="Mun")
    contact = _contact(low, body="Mun")
    changed = Elements(**{**propagate(low, 2 * DAY, SYS).elements.__dict__,
                          "sma": 230_000.0})
    event = man.check_contact(contact, _as_orbit(changed), "Mun", 2 * DAY, SYS)
    assert event is not None and event.kind == man.BURNED


# --------------------------------------------------------- undefined angles

def test_the_node_alone_means_nothing_for_an_equatorial_orbit():
    """
    LAN is undefined at zero inclination. Moving it while moving the
    argument of periapsis back by the same amount describes the identical
    orbit, and must not read as a manoeuvre.
    """
    flat = _elements(inc=math.radians(0.1), lan=0.0, ecc=0.1)
    contact = _contact(flat)
    drifted = propagate(flat, 3 * DAY, SYS).elements
    drifted = Elements(**{**drifted.__dict__,
                          "lan": drifted.lan + math.radians(170.0),
                          "lpe": drifted.lpe - math.radians(170.0)})
    assert man.check_contact(contact, _as_orbit(drifted), "Kerbin", 3 * DAY, SYS) is None


def test_the_periapsis_argument_alone_means_nothing_for_a_circular_orbit():
    circle = _elements(ecc=0.0005)
    contact = _contact(circle)
    drifted = propagate(circle, 3 * DAY, SYS).elements
    drifted = Elements(**{**drifted.__dict__,
                          "lpe": drifted.lpe + math.radians(300.0),
                          "mna": drifted.mna - math.radians(300.0)})
    assert man.check_contact(contact, _as_orbit(drifted), "Kerbin", 3 * DAY, SYS) is None


def test_an_inclined_orbit_does_report_a_node_change():
    el = _elements(inc=math.radians(28.5))
    contact = _contact(el)
    drifted = propagate(el, 3 * DAY, SYS).elements
    drifted = Elements(**{**drifted.__dict__,
                          "lan": drifted.lan + math.radians(5.0)})
    event = man.check_contact(contact, _as_orbit(drifted), "Kerbin", 3 * DAY, SYS)
    assert event is not None and "LAN" in event.elements


# ------------------------------------------------------------------ identity

def _vessel(pid: str, parts: list[str], name: str = "Craft") -> Node:
    v = Node("VESSEL")
    v.set("persistentId", pid)
    v.set("name", name)
    for part_pid in parts:
        p = Node("PART")
        p.set("persistentId", part_pid)
        v.children.append(p)
    return v


def _catalogue_tracking(*pids: str) -> Catalogue:
    cat = Catalogue(player="wade")
    for pid in pids:
        cat.observe(pid, "ed", TIER_IDENTIFIED, 0.0, "trackingstation",
                    name=f"Craft {pid}", body="1", orbit={"SMA": 700_000.0})
    return cat


def test_a_contact_that_simply_vanishes_is_lost():
    cat = _catalogue_tracking("1")
    before = [_vessel("1", ["a", "b"])]
    events = man.check_identity(cat, before, [], 5 * DAY)
    assert [e.kind for e in events] == [man.LOST]
    assert events[0].detail == "contact lost"


def test_landing_recovery_and_destruction_are_indistinguishable():
    """
    From a tracking station they are. Reporting which would be telling the
    observer something they did not earn.
    """
    cat = _catalogue_tracking("1")
    before = [_vessel("1", ["a"])]
    for after in ([], [_vessel("99", ["z"])]):
        events = man.check_identity(cat, before, after, DAY)
        assert all(e.detail == "contact lost" for e in events if e.kind == man.LOST)


def test_a_docking_is_reported_when_both_are_tracked():
    cat = _catalogue_tracking("1", "2")
    before = [_vessel("1", ["a", "b"]), _vessel("2", ["c"])]
    after = [_vessel("2", ["a", "b", "c"])]
    events = man.check_identity(cat, before, after, DAY, visible={"2"})
    docked = [e for e in events if e.kind == man.DOCKED]
    assert len(docked) == 1
    assert docked[0].partner == cat.by_target("2").contact_id


def test_docking_with_something_you_cannot_see_is_only_a_loss():
    cat = _catalogue_tracking("1")
    before = [_vessel("1", ["a", "b"]), _vessel("2", ["c"])]
    after = [_vessel("2", ["a", "b", "c"])]
    events = man.check_identity(cat, before, after, DAY, visible={"1"})
    assert [e.kind for e in events] == [man.LOST]


def test_a_split_creates_an_event_against_the_parent():
    cat = _catalogue_tracking("1")
    before = [_vessel("1", ["a", "b", "c"])]
    after = [_vessel("1", ["a", "b"]), _vessel("7", ["c"])]
    events = man.check_identity(cat, before, after, DAY)
    assert [e.kind for e in events] == [man.SPLIT]


def test_an_unrelated_new_vessel_is_not_a_split():
    cat = _catalogue_tracking("1")
    before = [_vessel("1", ["a"])]
    after = [_vessel("1", ["a"]), _vessel("8", ["brand-new"])]
    assert man.check_identity(cat, before, after, DAY) == []


# ------------------------------------------------------ measured behaviour

def test_no_false_positives_across_a_season_of_coasting():
    """
    The number that decides whether this feature is usable. A detector that
    cries wolf on ordinary orbits is worse than no detector.
    """
    flagged = 0
    total = 0
    for sma in (680_000, 700_000, 900_000, 2_000_000, 8_000_000):
        for ecc in (0.0, 0.001, 0.02, 0.2, 0.6):
            for inc in (0.0, 0.1, 28.5, 90.0, 140.0):
                el = _elements(sma=float(sma), ecc=ecc,
                               inc=math.radians(inc), mna=0.3)
                if el.periapsis < KERBIN.atmosphere_top:
                    continue
                contact = _contact(el)
                for days in (1, 7, 30, 90):
                    total += 1
                    later = propagate(el, days * DAY, SYS).elements
                    if man.check_contact(contact, _as_orbit(later), "Kerbin",
                                         days * DAY, SYS) is not None:
                        flagged += 1
    assert total > 300
    assert flagged == 0, f"{flagged}/{total} coasting orbits wrongly flagged"


@pytest.mark.parametrize("dv", [0.05, 0.1, 1.0, 10.0])
def test_the_noise_floor_sees_a_tiny_burn_a_week_later(dv):
    """
    With the delta-v gate opened, the element floor alone is very sensitive.
    Mean anomaly integrates: a burn changes the period, and a changed period
    compounds into a phase error every single orbit.

    This is what the tolerance table actually describes — a noise floor whose
    sensitivity is a function of how long it has been since you looked, not a
    constant. What gets *reported* is `minReportedDvMs`, which is why this
    test has to ask for the floor by name.
    """
    el = _elements(sma=800_000.0, ecc=0.01)
    contact = _contact(el)
    burned = _prograde_burn(propagate(el, DAY, SYS).elements, KERBIN.mu, DAY, dv)
    seen = propagate(burned, 7 * DAY, SYS).elements
    assert man.check_contact(contact, _as_orbit(seen), "Kerbin",
                             7 * DAY, SYS, min_delta_v=0.0) is not None


@pytest.mark.parametrize("dv", [0.05, 0.1])
def test_but_a_burn_under_the_reported_floor_is_not_news(dv):
    """
    The floor noticing is not the same as the player being told. A nudge of
    a few centimetres per second is exactly what a decoupler or a Kerbal
    pushing off produces, and reporting it would train everyone to ignore
    the feed.
    """
    el = _elements(sma=800_000.0, ecc=0.01)
    contact = _contact(el)
    burned = _prograde_burn(propagate(el, DAY, SYS).elements, KERBIN.mu, DAY, dv)
    seen = propagate(burned, 7 * DAY, SYS).elements
    assert man.check_contact(contact, _as_orbit(seen), "Kerbin",
                             7 * DAY, SYS) is None


def test_detection_floor_by_gap():
    """
    Measure the smallest burn seen at each gap, and pin the shape of it.

    A fresh contact is relatively deaf: one look an hour after the last and
    only a sizeable burn shows up. Leave it a month and almost anything
    does. That is the opposite of what intuition says about stale data, and
    it is worth a player knowing: a contact you have not looked at for
    weeks is a poor position fix but an excellent burn detector.
    """
    el = _elements(sma=800_000.0, ecc=0.01)
    floors = {}
    for hours in (1, 24, 24 * 7, 24 * 30):
        gap = hours * 3600.0
        contact = _contact(el)
        smallest = None
        dv = 100.0
        while dv > 1e-5:
            burned = _prograde_burn(el, KERBIN.mu, 0.0, dv)
            seen = propagate(burned, gap, SYS).elements
            if man.check_contact(contact, _as_orbit(seen), "Kerbin", gap, SYS,
                                 min_delta_v=0.0) is None:
                break
            smallest = dv
            dv /= 2.0
        floors[hours] = smallest

    # Sensitivity improves monotonically with the gap, and never gets worse.
    values = [floors[h] for h in (1, 24, 24 * 7, 24 * 30)]
    assert all(v is not None for v in values)
    assert values == sorted(values, reverse=True)
    assert values[0] < 2.0        # even an hour later, under 2 m/s
    assert values[-1] < 0.01      # a month later, centimetres per second


# ------------------------------------------------- degenerate orientations

def test_a_circular_orbit_compares_argument_of_latitude():
    """
    For a circular orbit the split between periapsis and anomaly is
    arbitrary — only their sum is real. Comparing them separately makes a
    coasting craft look like it manoeuvred the moment the two sides of the
    comparison come from different code.
    """
    circle = _elements(ecc=0.0)
    contact = _contact(circle)
    later = propagate(circle, 3 * DAY, SYS).elements

    # Move periapsis and anomaly in opposite directions: the craft is in
    # exactly the same place, described differently.
    shuffled = Elements(**{**later.__dict__,
                           "lpe": later.lpe + 1.0,
                           "mna": later.mna - 1.0})
    assert man.check_contact(contact, _as_orbit(shuffled), "Kerbin",
                             3 * DAY, SYS) is None


def test_a_circular_orbit_still_notices_a_real_move():
    circle = _elements(ecc=0.0)
    contact = _contact(circle)
    later = propagate(circle, 3 * DAY, SYS).elements
    moved = Elements(**{**later.__dict__, "mna": later.mna + math.radians(30)})
    event = man.check_contact(contact, _as_orbit(moved), "Kerbin", 3 * DAY, SYS,
                              min_delta_v=0.0)
    assert event is not None and "ARGLAT" in event.elements


def test_an_equatorial_orbit_compares_longitude_of_periapsis():
    flat = _elements(inc=math.radians(0.05), ecc=0.1)
    contact = _contact(flat)
    later = propagate(flat, 3 * DAY, SYS).elements
    shuffled = Elements(**{**later.__dict__,
                           "lan": later.lan + 0.8,
                           "lpe": later.lpe - 0.8})
    assert man.check_contact(contact, _as_orbit(shuffled), "Kerbin",
                             3 * DAY, SYS) is None


def test_a_circular_equatorial_orbit_compares_true_longitude_only():
    both = _elements(inc=math.radians(0.05), ecc=0.0)
    contact = _contact(both)
    later = propagate(both, 3 * DAY, SYS).elements
    shuffled = Elements(**{**later.__dict__,
                           "lan": later.lan + 0.5,
                           "lpe": later.lpe + 0.5,
                           "mna": later.mna - 1.0})
    assert man.check_contact(contact, _as_orbit(shuffled), "Kerbin",
                             3 * DAY, SYS) is None

    moved = Elements(**{**later.__dict__, "mna": later.mna + math.radians(20)})
    event = man.check_contact(contact, _as_orbit(moved), "Kerbin", 3 * DAY, SYS,
                              min_delta_v=0.0)
    assert event is not None and "LONGITUDE" in event.elements


def test_a_perfectly_circular_orbit_has_a_sane_detection_floor():
    """
    Before the degenerate angles were combined, e = 0 reported burns of a
    millionth of a metre per second — the parameterisation's noise, not the
    vessel's. The floor should look like the near-circular case, not like
    infinity.
    """
    circle = _elements(ecc=0.0)
    contact = _contact(circle)
    tiny = _prograde_burn(circle, KERBIN.mu, 0.0, 1e-4)
    seen = propagate(tiny, 3600.0, SYS).elements
    assert man.check_contact(contact, _as_orbit(seen), "Kerbin", 3600.0, SYS) is None


def test_a_lunar_gravity_assist_into_the_atmosphere_reads_as_decaying():
    """
    The one case in a 2,413-orbit coast sweep that reports anything, and it
    is right to: two Mun encounters pull the periapsis from 1,600 km down to
    190 km, which is inside the air. Nobody burned.
    """
    el = Elements(sma=8_000_000.0, ecc=0.8, inc=math.radians(179.9),
                  lpe=math.radians(45.0), lan=math.radians(117.0),
                  mna=0.37, eph=0.0, body="Kerbin")
    contact = _contact(el)
    assert el.periapsis > KERBIN.atmosphere_top        # it started safe
    result = propagate(el, 30 * DAY, SYS)
    assert [t.kind for t in result.transitions] == [
        "capture", "escape", "capture", "escape"]
    assert result.body == "Kerbin"
    assert result.elements.periapsis < KERBIN.atmosphere_top
    event = man.check_contact(contact, _as_orbit(result.elements),
                              result.body, 30 * DAY, SYS)
    assert event is not None and event.kind == man.DECAYING


# ------------------------------------------------- what the feed may say

def test_the_news_line_says_only_that_it_moved():
    """
    Element names and the delta-v estimate are intelligence products. They
    belong in the catalogue, where the player chose to go and look; putting
    them in the feed hands every observer a free flight analysis and buries
    the one thing that is actually news.
    """
    from merger import cli

    event = man.Event("c-0007", man.BURNED, (0.0, 7 * DAY),
                      detail="changed SMA, ECC, LPE, MNA; at least 29.95 m/s",
                      elements=("SMA", "ECC", "LPE", "MNA"),
                      delta_v=29.9482)
    line = cli._intel_line(event, None)

    assert "manoeuvred" in line
    assert "7.0d" in line
    for leaked in ("SMA", "ECC", "LPE", "MNA", "29.9", "m/s"):
        assert leaked not in line, f"{leaked!r} leaked into the news feed"

    # ...but the catalogue keeps all of it.
    stored = event.to_json()
    assert stored["elements"] == ["SMA", "ECC", "LPE", "MNA"]
    assert stored["deltaVMs"] == pytest.approx(29.9482)
    assert "at least 29.95 m/s" in stored["detail"]


def test_a_reference_body_change_is_reported_without_a_price():
    """
    Being somewhere the propagated path does not reach needs no delta-v
    estimate to be worth saying, and there is no sensible one to give: the
    two orbits are about different bodies.
    """
    el = _elements(sma=800_000.0, ecc=0.01)
    contact = _contact(el)
    seen = propagate(el, DAY, SYS).elements
    event = man.check_contact(contact, _as_orbit(seen), "Mun", DAY, SYS)
    assert event is not None
    assert event.kind == man.BURNED
    assert event.elements == ("REF",)
    assert event.delta_v is None
    assert "deltaVMs" not in event.to_json()
