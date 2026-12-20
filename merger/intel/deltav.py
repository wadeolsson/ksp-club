"""
How big a burn would explain this?

Element tolerances answer "did it move"; they cannot answer "did it move
*enough to care*". A Kerbal pushing off on EVA, a decoupler letting go of a
fairing, a vessel loading into physics range and settling — each nudges the
elements by an amount that is real, reproducible, and completely
uninteresting. A threshold in metres per second separates those from a
deliberate manoeuvre; a threshold in radians cannot.

The estimate here is the smallest single impulse that turns the predicted
orbit into the observed one. Two facts make it clean:

**Shape is phase-free.** The angular momentum vector h = r x v and the
eccentricity vector e = (v x h)/mu - r-hat are constants of a two-body
orbit. They do not depend on where the craft is along it, so comparing them
needs no epoch, no anomaly, and no angle unwrapping — which is the whole
reason mean anomaly is excluded from this calculation. Six numbers fix the
orbit's size, shape and orientation completely, including for retrograde and
circular and equatorial cases that classical elements cannot express.

**The response to an impulse is almost linear.** For a burn d at position r:

    dh = r x d                                       (exact)
    de = [ v x (r x d) + d x h + d x (r x d) ] / mu  (one quadratic term)

So at any candidate burn point the problem is a 6x3 least-squares fit, and
Gauss-Newton mops up the quadratic term in two or three passes.

What is *not* known is where along the orbit the burn happened, so the burn
point is searched. At the true burn point the fit is exact and the residual
falls to zero. Two orbits generally meet at two points; both explain the
observation, and the honest number to report is the cheaper of the two.

When the fit closes, the answer is the cheapest impulse that produces the
observed change, and `exact` says so. When it does not close — two burns, or
one long one — the figure is a best effort of the right order and `exact` is
False; it can land either side of what was really spent. Either way it is an
estimate of what a manoeuvre cost, never a claim about what was done.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from merger.intel.propagate import Elements, _rotate_to_inertial


# A fit this good means a single impulse really does explain the change,
# so the search may prefer a cheaper burn point over a better-fitting one.
EXACT_ENOUGH = 1e-7

SCAN_SAMPLES   = 360     # coarse sweep of the burn point, in true anomaly
REFINE_STEPS   = 60      # ternary-search iterations per local minimum

# Gauss-Newton converges linearly on the quadratic term, so a kilometre-per-
# second burn needs an order of magnitude more passes than a centimetre one.
# Ranking burn points does not: four passes already order them correctly, and
# the scan is where nearly all the work is. So the scan is cheap and the
# handful of refinement calls are thorough.
GAUSS_NEWTON_SCAN = 4
GAUSS_NEWTON_FIT  = 32


@dataclass(frozen=True)
class Estimate:
    """The cheapest single impulse consistent with the two orbits."""
    delta_v:   float            # m/s
    true_anomaly: float         # where on the predicted orbit it happened
    residual:  float            # 0 means a single impulse explains it exactly
    exact:     bool             # residual within EXACT_ENOUGH


# ------------------------------------------------------------- vectors

def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1],
            a[2] * b[0] - a[0] * b[2],
            a[0] * b[1] - a[1] * b[0])


def _norm(a):
    return math.sqrt(a[0] * a[0] + a[1] * a[1] + a[2] * a[2])


def _state_at(el: Elements, mu: float, nu: float):
    """Position and velocity at a true anomaly, without going via time."""
    p = el.sma * (1.0 - el.ecc * el.ecc)
    denominator = 1.0 + el.ecc * math.cos(nu)
    if denominator <= 0.0 or p <= 0.0:
        return None
    r = p / denominator
    h = math.sqrt(mu * p)
    return (_rotate_to_inertial(el, r * math.cos(nu), r * math.sin(nu)),
            _rotate_to_inertial(el, -mu / h * math.sin(nu),
                                mu / h * (el.ecc + math.cos(nu))))


def shape(el: Elements, mu: float):
    """(h, e) — the orbit's invariants, free of any epoch."""
    state = _state_at(el, mu, 0.0)
    if state is None:
        return None
    return shape_of_state(state[0], state[1], mu)


def shape_of_state(r_vec, v_vec, mu: float):
    h_vec = _cross(r_vec, v_vec)
    r = _norm(r_vec)
    v2 = sum(c * c for c in v_vec)
    rv = sum(a * b for a, b in zip(r_vec, v_vec))
    e_vec = tuple((v2 / mu - 1.0 / r) * a - (rv / mu) * b
                  for a, b in zip(r_vec, v_vec))
    return h_vec, e_vec


# ------------------------------------------------------- linear algebra

def _skew(a):
    """The matrix S with S @ x == a x x."""
    return ((0.0, -a[2], a[1]),
            (a[2], 0.0, -a[0]),
            (-a[1], a[0], 0.0))


def _matmul3(a, b):
    return tuple(tuple(sum(a[i][k] * b[k][j] for k in range(3))
                       for j in range(3)) for i in range(3))


def _solve3(m, rhs):
    """Gaussian elimination with partial pivoting. None if singular."""
    rows = [list(m[i]) + [rhs[i]] for i in range(3)]
    for col in range(3):
        pivot = max(range(col, 3), key=lambda r: abs(rows[r][col]))
        if abs(rows[pivot][col]) < 1e-300:
            return None
        rows[col], rows[pivot] = rows[pivot], rows[col]
        for r in range(col + 1, 3):
            factor = rows[r][col] / rows[col][col]
            for c in range(col, 4):
                rows[r][c] -= factor * rows[col][c]
    out = [0.0, 0.0, 0.0]
    for r in (2, 1, 0):
        total = rows[r][3] - sum(rows[r][c] * out[c] for c in range(r + 1, 3))
        out[r] = total / rows[r][r]
    return out


def _least_squares(a_rows, b):
    """Minimum-residual x for an over-determined A x = b, via A^T A."""
    ata = tuple(tuple(sum(row[i] * row[j] for row in a_rows)
                      for j in range(3)) for i in range(3))
    atb = tuple(sum(row[i] * value for row, value in zip(a_rows, b))
                for i in range(3))
    scale = sum(ata[i][i] for i in range(3))
    if scale <= 0.0:
        return None
    # A whisker of Tikhonov: without it a direction the orbit happens to be
    # insensitive to can come back as an enormous, meaningless burn.
    damped = tuple(tuple(ata[i][j] + (1e-14 * scale if i == j else 0.0)
                         for j in range(3)) for i in range(3))
    return _solve3(damped, atb)


# ------------------------------------------------------------ the fit

def _fit_at(el: Elements, mu: float, nu: float, target_h, target_e,
            h_scale: float, passes: int = GAUSS_NEWTON_SCAN):
    """
    The impulse at true anomaly `nu` that best produces the wanted change.

    Returns (delta_v_vector, residual) or None where the orbit has no point
    at that true anomaly (a hyperbola past its asymptote).
    """
    state = _state_at(el, mu, nu)
    if state is None:
        return None
    r_vec, v_vec = state
    h_vec, e_vec = shape_of_state(r_vec, v_vec, mu)

    skew_r = _skew(r_vec)
    skew_v = _skew(v_vec)
    skew_h = _skew(h_vec)
    vr = _matmul3(skew_v, skew_r)

    rows = [tuple(skew_r[i][j] / h_scale for j in range(3)) for i in range(3)]
    rows += [tuple((vr[i][j] - skew_h[i][j]) / mu for j in range(3))
             for i in range(3)]

    want = [(target_h[i] - h_vec[i]) / h_scale for i in range(3)]
    want += [target_e[i] - e_vec[i] for i in range(3)]

    delta = [0.0, 0.0, 0.0]
    residual = math.sqrt(sum(w * w for w in want))
    for _ in range(passes):
        step = _least_squares(rows, want)
        if step is None:
            break
        trial = [delta[i] + step[i] for i in range(3)]
        # Score the trial against the *exact* map, not the linear one.
        got_h, got_e = shape_of_state(
            r_vec, tuple(v_vec[i] + trial[i] for i in range(3)), mu)
        left = [(target_h[i] - got_h[i]) / h_scale for i in range(3)]
        left += [target_e[i] - got_e[i] for i in range(3)]
        score = math.sqrt(sum(value * value for value in left))
        if score >= residual:
            break
        delta, want, residual = trial, left, score

    return tuple(delta), residual


def estimate(predicted: Elements, observed: Elements, mu: float
             ) -> Estimate | None:
    """
    The smallest single impulse that turns `predicted` into `observed`.

    Both must be orbits about the same body. Returns None when no sensible
    answer exists — a degenerate conic, or a fit that will not converge.
    """
    if mu <= 0.0 or not predicted.closed and not math.isfinite(predicted.sma):
        return None

    want = shape(observed, mu)
    have = shape(predicted, mu)
    if want is None or have is None:
        return None
    target_h, target_e = want
    h_scale = _norm(have[0])
    if h_scale <= 0.0:
        return None

    scan = []
    for index in range(SCAN_SAMPLES):
        nu = -math.pi + 2.0 * math.pi * index / SCAN_SAMPLES
        fit = _fit_at(predicted, mu, nu, target_h, target_e, h_scale)
        scan.append((nu, fit))
    usable = [(nu, fit) for nu, fit in scan if fit is not None]
    if not usable:
        return None

    # Every local minimum of the residual is a candidate burn point. A pair
    # of orbits normally meets twice, and the two meetings cost different
    # amounts; taking the global residual minimum would sometimes report the
    # expensive one.
    candidates = []
    count = len(scan)
    for index in range(count):
        nu, fit = scan[index]
        if fit is None:
            continue
        before = scan[(index - 1) % count][1]
        after  = scan[(index + 1) % count][1]
        if before is not None and before[1] < fit[1]:
            continue
        if after is not None and after[1] < fit[1]:
            continue
        span = 2.0 * math.pi / SCAN_SAMPLES
        candidates.append(_refine(predicted, mu, nu - span, nu + span,
                                  target_h, target_e, h_scale))
    candidates = [c for c in candidates if c is not None]
    if not candidates:
        candidates = [(nu, fit) for nu, fit in usable]

    best_residual = min(fit[1] for _, fit in candidates)
    threshold = max(EXACT_ENOUGH, best_residual * 10.0)
    explained = [c for c in candidates if c[1][1] <= threshold] or candidates
    nu, (delta, residual) = min(
        explained, key=lambda c: math.sqrt(sum(d * d for d in c[1][0])))

    return Estimate(delta_v=math.sqrt(sum(d * d for d in delta)),
                    true_anomaly=nu, residual=residual,
                    exact=residual <= EXACT_ENOUGH)


def _refine(el: Elements, mu: float, low: float, high: float,
            target_h, target_e, h_scale: float):
    """Ternary search for the residual minimum inside one bracket."""
    def score(nu, passes=GAUSS_NEWTON_SCAN):
        return _fit_at(el, mu, nu, target_h, target_e, h_scale, passes)

    for _ in range(REFINE_STEPS):
        a = low + (high - low) / 3.0
        b = high - (high - low) / 3.0
        fa, fb = score(a), score(b)
        if fa is None or fb is None:
            break
        if fa[1] < fb[1]:
            high = b
        else:
            low = a
    nu = (low + high) / 2.0
    fit = score(nu, GAUSS_NEWTON_FIT)
    return None if fit is None else (nu, fit)
