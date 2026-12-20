"""
Patched-conic propagation: where a vessel will be, given where it was.

This is the arithmetic the whole intelligence system rests on. A contact
stores an orbit and the epoch it was observed at; everything the merger later
says about that contact — is it where we thought, did it burn, did it leave —
comes from propagating those elements forward and comparing.

Two rules, both load-bearing:

  * **Always propagate from the original epoch.** Never step from last week's
    answer to this week's. Stepping accumulates error in proportion to how
    often you do it, and the whole point of a conic is that it does not need
    to be integrated: the position at any time is a closed-form function of
    the elements and the epoch. A season of stepping would drift far enough
    to look like a manoeuvre.

  * **Compare elements, never positions.** Handled by the caller, but it is
    why this module returns elements rather than vectors.

Angles follow KSP's save format at the boundary — INC, LPE and LAN in
degrees, MNA in radians — and are radians everywhere inside.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, replace

from merger.intel.bodies import Body, System, system
from merger.merge.subspace import wrap_angle


# Kepler's equation is solved by Newton's method. Twelve digits is far beyond
# what KSP stores and costs a handful of iterations.
_TOLERANCE = 1e-12
_MAX_ITERATIONS = 80

# A patched-conic path can cross several boundaries, but not many, and a
# runaway loop in a merge is worse than an imprecise answer.
MAX_TRANSITIONS = 8

# How finely the capture search samples when it is close. The Mun crosses its
# own SOI diameter in about 500 s, so a step much coarser than this can step
# straight over an encounter.
CAPTURE_STEP_SECONDS = 120.0

# When the two are nowhere near each other, stepping at that resolution is
# waste: a year-long gap would take two and a half million evaluations, and
# stale contacts are exactly the ones with long gaps. The step is therefore
# scaled by how long the pair would need to close the distance between them
# even travelling straight at each other at an impossible speed, which can
# never skip an encounter.
CAPTURE_STEP_MAX_SECONDS = 6 * 3600.0
_CLOSING_SPEED_MARGIN = 1.5

# At the instant of a transition the vessel sits exactly on the boundary, so
# the next search sees a crossing at zero elapsed time and bounces back the
# way it came. Events must be at least this far after the epoch they are
# searched from, and the body just left is treated as outside until the
# vessel has genuinely cleared it.
_EVENT_EPSILON = 1.0


@dataclass(frozen=True)
class Elements:
    """A conic, in radians, about a named body."""
    sma: float
    ecc: float
    inc: float
    lpe: float
    lan: float
    mna: float
    eph: float
    body: str

    @property
    def periapsis(self) -> float:
        return self.sma * (1.0 - self.ecc)

    @property
    def apoapsis(self) -> float:
        """Negative for a hyperbola, which never comes back."""
        return self.sma * (1.0 + self.ecc)

    @property
    def closed(self) -> bool:
        return self.ecc < 1.0 and self.sma > 0.0

    # --- save-file conversion ---

    @classmethod
    def from_save(cls, orbit, body: str) -> "Elements":
        """From an ORBIT node's values. Degrees for INC/LPE/LAN, radians MNA."""
        def num(key: str, default: float = 0.0) -> float:
            raw = orbit.get(key, "")
            try:
                return float(raw)
            except (TypeError, ValueError):
                return default
        return cls(
            sma=num("SMA"), ecc=num("ECC"),
            inc=math.radians(num("INC")),
            lpe=math.radians(num("LPE")),
            lan=math.radians(num("LAN")),
            mna=num("MNA"), eph=num("EPH"), body=body,
        )

    @classmethod
    def from_dict(cls, data: dict, body: str) -> "Elements":
        """From a catalogue entry, which stores exactly what the save had."""
        def num(key: str, default: float = 0.0) -> float:
            try:
                return float(data.get(key, default))
            except (TypeError, ValueError):
                return default
        return cls(
            sma=num("SMA"), ecc=num("ECC"),
            inc=math.radians(num("INC")),
            lpe=math.radians(num("LPE")),
            lan=math.radians(num("LAN")),
            mna=num("MNA"), eph=num("EPH"), body=body,
        )

    def to_dict(self, ref: str | int | None = None) -> dict:
        out = {
            "SMA": self.sma, "ECC": self.ecc,
            "INC": math.degrees(self.inc),
            "LPE": math.degrees(self.lpe),
            "LAN": math.degrees(self.lan),
            "MNA": self.mna, "EPH": self.eph,
        }
        if ref is not None:
            out["REF"] = ref
        return out


@dataclass(frozen=True)
class Transition:
    """One sphere-of-influence crossing on the propagated path."""
    ut:      float
    kind:    str     # "escape" | "capture"
    leaving: str
    entering: str


@dataclass(frozen=True)
class Propagated:
    elements:    Elements
    transitions: tuple[Transition, ...] = ()
    truncated:   bool = False   # ran out of transitions before reaching the UT

    @property
    def body(self) -> str:
        return self.elements.body

    @property
    def changed_body(self) -> bool:
        return bool(self.transitions)


# --------------------------------------------------------------- Kepler

def mean_motion(sma: float, mu: float) -> float:
    return math.sqrt(mu / abs(sma) ** 3)


def solve_eccentric(mean_anomaly: float, ecc: float) -> float:
    """
    Kepler's equation, M = E - e sin E, safeguarded against its own
    awkwardness near e = 1.

    Newton alone is fast and occasionally wrong here: at high eccentricity
    the derivative nearly vanishes at periapsis and a step can throw the
    guess right across the orbit, after which it converges confidently to
    the wrong answer. Since E - M = e sin E, the solution is always within e
    of M, which gives a bracket Newton is not allowed to leave — and
    bisection inside it always gets there.
    """
    m = wrap_angle(mean_anomaly)
    e = max(0.0, min(ecc, 0.999999))
    if e == 0.0:
        return m

    low, high = m - e, m + e
    guess = m if e < 0.8 else m + math.copysign(0.85 * e, m or 1.0)

    for _ in range(_MAX_ITERATIONS):
        f = guess - e * math.sin(guess) - m
        if f > 0:
            high = guess
        else:
            low = guess
        fp = 1.0 - e * math.cos(guess)
        step = f / fp if abs(fp) > 1e-15 else 0.0
        nxt = guess - step
        if not (low <= nxt <= high) or step == 0.0:
            nxt = (low + high) / 2.0
        if abs(nxt - guess) < _TOLERANCE:
            return nxt
        guess = nxt
    return guess


def solve_hyperbolic(mean_anomaly: float, ecc: float) -> float:
    """M = e sinh H - H, by Newton's method. Not wrapped: H is unbounded."""
    m = mean_anomaly
    guess = math.asinh(m / ecc) if m != 0 else 0.0
    for _ in range(_MAX_ITERATIONS):
        f = ecc * math.sinh(guess) - guess - m
        fp = ecc * math.cosh(guess) - 1.0
        step = f / fp if abs(fp) > 1e-15 else f
        guess -= step
        if abs(step) < _TOLERANCE:
            break
    return guess


def true_anomaly_at(el: Elements, mu: float, ut: float) -> float:
    """True anomaly, propagated from the elements' own epoch."""
    dt = ut - el.eph
    n = mean_motion(el.sma, mu)
    if el.ecc < 1.0:
        E = solve_eccentric(el.mna + n * dt, el.ecc)
        return 2.0 * math.atan2(
            math.sqrt(1.0 + el.ecc) * math.sin(E / 2.0),
            math.sqrt(1.0 - el.ecc) * math.cos(E / 2.0),
        )
    H = solve_hyperbolic(el.mna + n * dt, el.ecc)
    return 2.0 * math.atan2(
        math.sqrt(el.ecc + 1.0) * math.tanh(H / 2.0),
        math.sqrt(el.ecc - 1.0),
    )


def mean_anomaly_at(el: Elements, mu: float, ut: float) -> float:
    """Mean anomaly at `ut`, unwrapped, exactly as KSP would store it."""
    return el.mna + mean_motion(el.sma, mu) * (ut - el.eph)


def radius_at_true_anomaly(el: Elements, nu: float) -> float:
    p = el.sma * (1.0 - el.ecc * el.ecc)
    return p / (1.0 + el.ecc * math.cos(nu))


# --------------------------------------------------------- state vectors

def _rotate_to_inertial(el: Elements, x: float, y: float) -> tuple[float, float, float]:
    """Perifocal to body-centred inertial, by the usual three rotations."""
    cos_w, sin_w = math.cos(el.lpe), math.sin(el.lpe)
    cos_O, sin_O = math.cos(el.lan), math.sin(el.lan)
    cos_i, sin_i = math.cos(el.inc), math.sin(el.inc)

    xw = x * cos_w - y * sin_w
    yw = x * sin_w + y * cos_w

    yi = yw * cos_i
    zi = yw * sin_i

    return (xw * cos_O - yi * sin_O,
            xw * sin_O + yi * cos_O,
            zi)


def state_vector(el: Elements, mu: float, ut: float
                 ) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """Position and velocity about `el.body`, in m and m/s."""
    nu = true_anomaly_at(el, mu, ut)
    p = el.sma * (1.0 - el.ecc * el.ecc)
    r = p / (1.0 + el.ecc * math.cos(nu))

    x, y = r * math.cos(nu), r * math.sin(nu)
    h = math.sqrt(mu * abs(p))
    vx = -mu / h * math.sin(nu)
    vy = mu / h * (el.ecc + math.cos(nu))

    return _rotate_to_inertial(el, x, y), _rotate_to_inertial(el, vx, vy)


def elements_from_state(r_vec, v_vec, mu: float, ut: float, body: str) -> Elements:
    """The inverse: classical elements from position and velocity."""
    rx, ry, rz = r_vec
    vx, vy, vz = v_vec
    r = math.sqrt(rx * rx + ry * ry + rz * rz)
    v2 = vx * vx + vy * vy + vz * vz

    hx = ry * vz - rz * vy
    hy = rz * vx - rx * vz
    hz = rx * vy - ry * vx
    h = math.sqrt(hx * hx + hy * hy + hz * hz)

    energy = v2 / 2.0 - mu / r
    sma = -mu / (2.0 * energy) if abs(energy) > 1e-18 else float("inf")

    ex = (v2 / mu - 1.0 / r) * rx - (rx * vx + ry * vy + rz * vz) / mu * vx
    ey = (v2 / mu - 1.0 / r) * ry - (rx * vx + ry * vy + rz * vz) / mu * vy
    ez = (v2 / mu - 1.0 / r) * rz - (rx * vx + ry * vy + rz * vz) / mu * vz
    ecc = math.sqrt(ex * ex + ey * ey + ez * ez)

    inc = math.acos(max(-1.0, min(1.0, hz / h))) if h > 0 else 0.0

    nx, ny = -hy, hx
    n = math.sqrt(nx * nx + ny * ny)

    if n > 1e-9:
        lan = math.atan2(ny, nx)
        lpe = math.acos(max(-1.0, min(1.0, (nx * ex + ny * ey) / (n * ecc)))) \
            if ecc > 1e-11 else 0.0
        if ez < 0:
            lpe = -lpe
    else:
        # Equatorial: the ascending node is undefined, so put it at zero and
        # measure the periapsis from the reference direction instead.
        #
        # The sign matters. A retrograde equatorial orbit — which is what a
        # Mun arrival looks like from the Mun, since the vessel overtakes it
        # from behind — has inclination pi, and the rotation back out to
        # inertial coordinates then mirrors the y axis. Measuring the
        # periapsis the prograde way puts the whole orbit on the wrong side
        # of the body: the shape is right and the position is nowhere near.
        lan = 0.0
        if ecc > 1e-11:
            lpe = math.atan2(ey, ex) if hz >= 0 else math.atan2(-ey, ex)
        else:
            lpe = 0.0

    if ecc > 1e-11:
        nu = math.acos(max(-1.0, min(1.0, (ex * rx + ey * ry + ez * rz) / (ecc * r))))
        if rx * vx + ry * vy + rz * vz < 0:
            nu = -nu
    elif n > 1e-9:
        nu = math.atan2(ry, rx) - lan - lpe
    else:
        nu = (math.atan2(ry, rx) if hz >= 0 else math.atan2(-ry, rx)) - lpe

    if ecc < 1.0:
        E = 2.0 * math.atan2(math.sqrt(1.0 - ecc) * math.sin(nu / 2.0),
                             math.sqrt(1.0 + ecc) * math.cos(nu / 2.0))
        mna = E - ecc * math.sin(E)
    else:
        H = 2.0 * math.atanh(
            max(-0.999999999, min(0.999999999,
                math.sqrt((ecc - 1.0) / (ecc + 1.0)) * math.tan(nu / 2.0)))
        )
        mna = ecc * math.sinh(H) - H

    return Elements(sma=sma, ecc=ecc, inc=inc, lpe=wrap_angle(lpe),
                    lan=wrap_angle(lan), mna=mna, eph=ut, body=body)


def body_state(body: Body, sys: System, ut: float
               ) -> tuple[tuple[float, float, float], tuple[float, float, float]]:
    """Where a moon or planet itself is, about its parent, at `ut`."""
    parent = sys.parent_of(body)
    if parent is None or body.orbit is None:
        return (0.0, 0.0, 0.0), (0.0, 0.0, 0.0)
    el = Elements(
        sma=float(body.orbit["sma"]), ecc=float(body.orbit["ecc"]),
        inc=math.radians(float(body.orbit["inc"])),
        lpe=math.radians(float(body.orbit["lpe"])),
        lan=math.radians(float(body.orbit["lan"])),
        mna=float(body.orbit["mna"]), eph=float(body.orbit["eph"]),
        body=parent.name,
    )
    return state_vector(el, parent.mu, ut)


# ------------------------------------------------------- SOI transitions

def _escape_time(el: Elements, body: Body, mu: float,
                 start_ut: float, end_ut: float) -> float | None:
    """
    When the vessel's radius first reaches the SOI boundary, or None.

    Solved from the conic rather than searched: r = SOI gives a true anomaly
    directly, and the time follows from the anomaly. A closed orbit whose
    apoapsis is inside the SOI can never escape, which is the common case and
    costs one comparison.
    """
    soi = body.soi
    if math.isinf(soi):
        return None
    if el.closed and el.apoapsis < soi:
        return None

    p = el.sma * (1.0 - el.ecc * el.ecc)
    if el.ecc <= 1e-12:
        return None                       # circular: either always out or never
    cos_nu = (p / soi - 1.0) / el.ecc
    if not -1.0 <= cos_nu <= 1.0:
        return None
    nu_exit = math.acos(cos_nu)           # outbound leg

    n = mean_motion(el.sma, mu)
    if el.ecc < 1.0:
        E = 2.0 * math.atan2(math.sqrt(1.0 - el.ecc) * math.sin(nu_exit / 2.0),
                             math.sqrt(1.0 + el.ecc) * math.cos(nu_exit / 2.0))
        m_exit = E - el.ecc * math.sin(E)
        period = 2.0 * math.pi / n
        # The first crossing at or after start_ut.
        base = el.eph + (m_exit - el.mna) / n
        if base < start_ut:
            base += math.ceil((start_ut - base) / period) * period
        return base if base <= end_ut else None

    H = 2.0 * math.atanh(
        max(-0.999999999, min(0.999999999,
            math.sqrt((el.ecc - 1.0) / (el.ecc + 1.0)) * math.tan(nu_exit / 2.0)))
    )
    m_exit = el.ecc * math.sinh(H) - H
    t_exit = el.eph + (m_exit - el.mna) / n
    return t_exit if start_ut <= t_exit <= end_ut else None


def _could_meet(el: Elements, child: Body) -> bool:
    """
    Cheap rejection before the capture search.

    A vessel whose orbit never reaches the moon's distance cannot encounter
    it, and almost every vessel in a career is in low orbit around its
    primary. Skipping those is what keeps a merge under a minute.
    """
    child_r = float(child.orbit["sma"])
    reach = child_r + child.soi
    floor = child_r - child.soi
    if el.closed:
        return el.periapsis <= reach and el.apoapsis >= floor
    return el.periapsis <= reach


def _capture_time(el: Elements, body: Body, mu: float, sys: System,
                  start_ut: float, end_ut: float,
                  just_left: str | None = None) -> tuple[float, Body] | None:
    """
    The first time the vessel comes inside a child body's SOI, or None.

    Sampled and then bisected. There is no closed form here: the moon is
    moving too, so the distance between them is not a conic. The sampling
    step is chosen against the fastest crossing in the system rather than
    tuned for speed, because a missed encounter is a wrong answer.
    """
    best: tuple[float, Body] | None = None
    for child in sys.children(body):
        if child.orbit is None or not _could_meet(el, child):
            continue

        def separation(t: float, child=child) -> float:
            (vx, vy, vz), _ = state_vector(el, mu, t)
            (cx, cy, cz), _ = body_state(child, sys, t)
            dx, dy, dz = vx - cx, vy - cy, vz - cz
            return math.sqrt(dx * dx + dy * dy + dz * dz) - child.soi

        # A speed neither body can exceed: the vessel at its own periapsis
        # plus the moon on its orbit, with margin. Dividing the remaining
        # separation by this gives a time the pair certainly cannot close in.
        v_peri = math.sqrt(mu * (2.0 / max(el.periapsis, 1.0)
                                 - (1.0 / el.sma if el.closed else 0.0)))
        v_child = math.sqrt(mu / float(child.orbit["sma"]))
        closing_cap = (v_peri + v_child) * _CLOSING_SPEED_MARGIN

        def safe_step(gap: float) -> float:
            return max(CAPTURE_STEP_SECONDS,
                       min(CAPTURE_STEP_MAX_SECONDS, gap / closing_cap))

        limit = end_ut if best is None else min(end_ut, best[0])
        previous_t = start_ut
        previous = separation(start_ut)
        if previous < 0:
            if child.name != just_left:
                best = (start_ut, child)
                continue
            # Just escaped this one: it is still within a rounding error of
            # the boundary. Wait until it is properly outside before the
            # search is allowed to find it again.
            cleared = False
            t_out = start_ut
            while t_out < limit:
                t_out = min(t_out + CAPTURE_STEP_SECONDS, limit)
                value = separation(t_out)
                if value > 0:
                    previous_t, previous, cleared = t_out, value, True
                    break
            if not cleared:
                continue

        t = previous_t
        while t < limit:
            t = min(t + safe_step(max(previous, 0.0)), limit)
            current = separation(t)
            if current < 0:
                low, high = previous_t, t
                for _ in range(60):
                    mid = (low + high) / 2.0
                    if separation(mid) < 0:
                        high = mid
                    else:
                        low = mid
                    if high - low < 1e-6:
                        break
                best = (high, child)
                break
            previous_t, previous = t, current
    return best


def propagate(el: Elements, target_ut: float,
              sys: System | None = None,
              max_transitions: int = MAX_TRANSITIONS) -> Propagated:
    """
    Carry an orbit to `target_ut`, crossing spheres of influence as needed.

    Works in either direction in time: the conic does not care, and a
    contact observed after a player's own clock has to be read backwards.
    Backwards through a *transition* is not attempted, because the patched
    path is only single-valued forwards; the elements come back unchanged
    with `truncated` set rather than silently wrong.
    """
    sys = sys or system()
    body = sys.find(el.body)
    if body is None:
        return Propagated(el, (), truncated=True)

    current = el if isinstance(el.body, str) else replace(el, body=body.name)
    current = replace(current, body=body.name)
    transitions: list[Transition] = []

    if target_ut < current.eph:
        # Reading backwards: exact within the SOI, and we do not guess at
        # which body it was in before that.
        return Propagated(_restate(current, body.mu, target_ut), ())

    just_left: str | None = None
    for _ in range(max_transitions):
        earliest = current.eph + _EVENT_EPSILON
        escape = _escape_time(current, body, body.mu, earliest, target_ut)
        capture = _capture_time(current, body, body.mu, sys,
                                current.eph, target_ut, just_left)
        if capture is not None and capture[0] < earliest:
            capture = None

        event_ut, kind, other = None, "", None
        if escape is not None:
            event_ut, kind, other = escape, "escape", sys.parent_of(body)
        if capture is not None and (event_ut is None or capture[0] < event_ut):
            event_ut, kind, other = capture[0], "capture", capture[1]

        if event_ut is None or other is None:
            return Propagated(_restate(current, body.mu, target_ut),
                              tuple(transitions))

        r_vec, v_vec = state_vector(current, body.mu, event_ut)
        if kind == "escape":
            parent = other
            pr, pv = body_state(body, sys, event_ut)
            r_vec = tuple(a + b for a, b in zip(r_vec, pr))
            v_vec = tuple(a + b for a, b in zip(v_vec, pv))
            new_body, new_mu = parent, parent.mu
        else:
            child = other
            cr, cv = body_state(child, sys, event_ut)
            r_vec = tuple(a - b for a, b in zip(r_vec, cr))
            v_vec = tuple(a - b for a, b in zip(v_vec, cv))
            new_body, new_mu = child, child.mu

        transitions.append(Transition(ut=event_ut, kind=kind,
                                      leaving=body.name, entering=new_body.name))
        current = elements_from_state(r_vec, v_vec, new_mu, event_ut, new_body.name)
        just_left = body.name
        body = new_body

        if event_ut >= target_ut:
            return Propagated(current, tuple(transitions))

    return Propagated(_restate(current, body.mu, target_ut),
                      tuple(transitions), truncated=True)


def _restate(el: Elements, mu: float, ut: float) -> Elements:
    """
    The same conic, re-expressed at a new epoch.

    Only the anomaly and the epoch move. Re-deriving the shape from a state
    vector would be the same orbit plus rounding, and the shape is what the
    manoeuvre test compares.
    """
    if ut == el.eph:
        return el
    return replace(el, mna=mean_anomaly_at(el, mu, ut), eph=ut)
