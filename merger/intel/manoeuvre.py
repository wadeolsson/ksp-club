"""
Noticing that something moved.

A contact stores an orbit and the time it was seen. When it is seen again,
the merger propagates the stored elements forward to the new observation and
asks whether the two agree. If they do not, the target burned — and the
honest thing to report is *when it could have happened*, not where it went.
A window of "some time in the last nine days" is a real intelligence product;
a position fix the observer never earned is not.

Three deliberate choices.

**Elements, not positions.** A mean-anomaly error of a hundredth of a radian
puts a low-orbit vessel kilometres from where you predicted, and a whole
season of coasting will do that from nothing but the rounding in the save
file. Comparing shape and orientation separates "my arithmetic drifted" from
"they lit the engine".

**Angles compared through `angle_difference`.** KSP's stored mean anomaly
winds past 2*pi and keeps going — 164 of the 174 orbits in this club's world
are outside -pi..pi, one at 1252 radians. Subtracting those directly reports
a burn on every coasting vessel in the game.

**Drag is not a manoeuvre.** An orbit whose periapsis is inside the
atmosphere decays on its own. Reporting that as a burn would be wrong, and
it would also waste the one thing the player gets out of this: knowing that
somebody chose to do something.

**The threshold is in metres per second.** Element tolerances are a noise
floor: they say the numbers moved further than arithmetic explains. They
cannot say whether a human caused it, because a Kerbal stepping outside, a
fairing coming off and a vessel settling into physics range all move the
numbers too. So anything past the floor goes to `deltav.estimate`, and only
a burn worth at least `MIN_REPORTED_DV` is reported. The floor still matters
underneath: it keeps the expensive fit off the thousands of contacts that
simply coasted.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from merger.intel import catalogue as cat
from merger.intel import deltav
from merger.intel import propagate as prop
from merger.intel.bodies import System, system
from merger.merge.subspace import angle_difference


# --- event kinds ---

BURNED   = "burned"     # the elements disagree: they manoeuvred
DECAYING = "decaying"   # the orbit is falling on its own
DOCKED   = "docked"     # it joined another craft
SPLIT    = "split"      # something came off it
LOST     = "lost"       # it is gone, and you do not get to know how


# --- tolerances -----------------------------------------------------------
#
# PROVISIONAL. These are the plan's starting values and have not yet been
# checked against recorded save pairs from real play; they are the one part
# of this module that should be expected to move. Each is a threshold on an
# element, not on a position.
#
# The reasoning behind the two that are skipped rather than loosened: the
# longitude of the ascending node is undefined for an equatorial orbit and
# the argument of periapsis is undefined for a circular one, so near those
# limits both wander freely while the orbit itself does not change at all.
# A tolerance cannot fix that; only not looking can.

SMA_RELATIVE   = 0.002              # 0.2%
ECC_ABSOLUTE   = 0.002
INC_RADIANS    = math.radians(0.05)
LAN_RADIANS    = math.radians(0.1)
AOP_RADIANS    = math.radians(0.2)
MNA_RADIANS    = math.radians(1.0)

INC_FLOOR      = math.radians(0.5)    # below this, LAN is meaningless
ECC_FLOOR      = 0.005                # below this, AOP is meaningless

TOLERANCES_ARE_PROVISIONAL = True


# The reported sensitivity. Overridable as `minReportedDvMs` in
# config/intel.json. PROVISIONAL: it wants setting from recorded save pairs
# for a physics load-in with no burn, an EVA and re-board, a small decouple
# and a 0.1 m/s RCS nudge — the four things that must stay below it.
MIN_REPORTED_DV = 0.5                 # m/s


@dataclass
class Event:
    """Something the observer may be told about a contact."""
    contact_id: str
    kind:       str
    window:     tuple[float, float]
    detail:     str = ""
    elements:   tuple[str, ...] = ()     # which ones disagreed
    partner:    str = ""                 # the other contact, for a dock
    new_contact: str = ""                # the piece, for a split
    delta_v:    float | None = None      # m/s, the cheapest burn that fits

    def to_json(self) -> dict:
        out: dict = {"type": self.kind, "window": list(self.window)}
        if self.detail:
            out["detail"] = self.detail
        if self.elements:
            out["elements"] = list(self.elements)
        if self.delta_v is not None:
            out["deltaVMs"] = round(self.delta_v, 4)
        if self.partner:
            out["partner"] = self.partner
        if self.new_contact:
            out["newContact"] = self.new_contact
        return out


# --------------------------------------------------------------- elements

def compare(predicted: prop.Elements, observed: prop.Elements,
            atmosphere_top: float, has_atmosphere: bool = True
            ) -> tuple[list[str], bool]:
    """
    Which elements disagree, and whether the orbit is merely decaying.

    Returns (names, decaying). An empty list means the target coasted.

    Only a body with air gets the decay excuse. A periapsis below the
    surface of an airless body is not an orbit quietly falling in; it is
    somebody aiming at the ground, which is exactly the sort of thing the
    observer wants to be told about.
    """
    decaying = has_atmosphere and (observed.periapsis < atmosphere_top
                                   or predicted.periapsis < atmosphere_top)
    off: list[str] = []

    if not decaying:
        if predicted.sma != 0 and abs(observed.sma - predicted.sma) / abs(predicted.sma) > SMA_RELATIVE:
            off.append("SMA")
        if abs(observed.ecc - predicted.ecc) > ECC_ABSOLUTE:
            off.append("ECC")

    if abs(observed.inc - predicted.inc) > INC_RADIANS:
        off.append("INC")

    # The orientation angles are not independently meaningful near the
    # degenerate cases, and skipping them outright throws away the one thing
    # that *is*. For a circular orbit the split between argument of periapsis
    # and mean anomaly is arbitrary but their sum — where the craft is around
    # the ring — is exact. The same goes for the node on an equatorial orbit.
    # Comparing the well-defined sum keeps the sensitivity without inheriting
    # the noise, which matters because the predicted and observed elements
    # come from different code: ours and KSP's.
    inclined   = max(predicted.inc, observed.inc) >= INC_FLOOR
    elliptical = max(predicted.ecc, observed.ecc) >= ECC_FLOOR

    def differs(name: str, a: float, b: float, tolerance: float) -> None:
        if abs(angle_difference(a, b)) > tolerance:
            off.append(name)

    if inclined and elliptical:
        differs("LAN", observed.lan, predicted.lan, LAN_RADIANS)
        differs("AOP", observed.lpe, predicted.lpe, AOP_RADIANS)
        if not decaying:
            differs("MNA", observed.mna, predicted.mna, MNA_RADIANS)
    elif inclined:
        # Circular: argument of latitude, not periapsis plus anomaly.
        differs("LAN", observed.lan, predicted.lan, LAN_RADIANS)
        if not decaying:
            differs("ARGLAT", observed.lpe + observed.mna,
                    predicted.lpe + predicted.mna, MNA_RADIANS)
    elif elliptical:
        # Equatorial: longitude of periapsis, not node plus argument.
        differs("LPE", observed.lan + observed.lpe,
                predicted.lan + predicted.lpe, AOP_RADIANS)
        if not decaying:
            differs("MNA", observed.mna, predicted.mna, MNA_RADIANS)
    elif not decaying:
        # Circular and equatorial: only the true longitude means anything.
        differs("LONGITUDE", observed.lan + observed.lpe + observed.mna,
                predicted.lan + predicted.lpe + predicted.mna, MNA_RADIANS)

    return off, decaying


def check_contact(contact: cat.Contact, observed_orbit: dict, observed_body: str,
                  observed_ut: float, sys: System | None = None,
                  min_delta_v: float = MIN_REPORTED_DV) -> Event | None:
    """
    Compare one contact against one fresh observation of it.

    Returns an Event when something happened, None when the target coasted
    or when whatever it did was smaller than `min_delta_v`.
    """
    sys = sys or system()
    if not contact.orbit or observed_ut <= contact.observed_ut:
        return None

    stored_body = sys.find(contact.body)
    fresh_body  = sys.find(observed_body)
    if stored_body is None or fresh_body is None:
        return None

    window = (contact.observed_ut, observed_ut)

    stored = prop.Elements.from_dict(contact.orbit, stored_body.name)
    result = prop.propagate(stored, observed_ut, sys)

    if result.truncated:
        # The patched path could not be followed all the way. Saying nothing
        # is better than asserting a burn we cannot stand behind.
        return None

    observed = prop.Elements.from_dict(observed_orbit, fresh_body.name)

    if result.body != fresh_body.name:
        expected = " via " + " → ".join(
            f"{t.leaving}→{t.entering}" for t in result.transitions
        ) if result.transitions else ""
        return Event(
            contact.contact_id, BURNED, window,
            detail=(f"expected to be at {result.body}{expected}, "
                    f"found at {fresh_body.name}"),
            elements=("REF",),
        )

    off, decaying = compare(result.elements, observed,
                            fresh_body.atmosphere_top, fresh_body.has_atmosphere)

    if decaying and not off:
        return Event(contact.contact_id, DECAYING, window,
                     detail="periapsis is inside the atmosphere")
    if not off:
        return None

    # Past the noise floor. Now the real question: how big a burn was it?
    estimate = deltav.estimate(result.elements, observed, fresh_body.mu)
    if estimate is None:
        # No fit to be had. The elements moved and that is all we know, so
        # say so rather than silently dropping a real event.
        return Event(contact.contact_id, BURNED, window,
                     detail="changed " + ", ".join(off), elements=tuple(off))
    if estimate.delta_v < min_delta_v:
        return None

    detail = (f"changed {', '.join(off)}; at least "
              f"{estimate.delta_v:.2f} m/s")
    if not estimate.exact:
        detail += " (no single burn fits; more than one, or a long one)"
    return Event(contact.contact_id, BURNED, window, detail=detail,
                 elements=tuple(off), delta_v=estimate.delta_v)


# --------------------------------------------------------------- identity

def part_owners(vessels) -> dict[str, str]:
    """part persistentId → the vessel persistentId holding it."""
    out: dict[str, str] = {}
    for vessel in vessels:
        vessel_pid = vessel.get("persistentId", "")
        if not vessel_pid:
            continue
        for part in vessel.get_children("PART"):
            part_pid = part.get("persistentId", "")
            if part_pid:
                out[part_pid] = vessel_pid
    return out


def check_identity(catalogue: cat.Catalogue, before, after,
                   ut: float, visible: set[str] | None = None) -> list[Event]:
    """
    Dockings, splits and disappearances, by following parts between merges.

    A vessel is not a thing KSP keeps; it is whatever collection of parts is
    currently joined together. Docking destroys two ids and makes a third,
    undocking does the reverse, and from the outside both look like a
    contact vanishing. Following the parts is the only way to tell which.

    `visible` limits what the observer is allowed to be told about — you
    cannot be told what your contact docked *with* unless you were tracking
    that too.
    """
    after_ids = {v.get("persistentId", "") for v in after}
    before_parts = part_owners(before)
    after_parts  = part_owners(after)
    before_by_id = {v.get("persistentId", ""): v for v in before}

    known = {c.target_pid: c for c in catalogue.contacts.values()}
    events: list[Event] = []

    for target_pid, contact in known.items():
        if target_pid in after_ids:
            continue
        window = (contact.observed_ut, ut)

        old_vessel = before_by_id.get(target_pid)
        destinations: dict[str, int] = {}
        if old_vessel is not None:
            for part in old_vessel.get_children("PART"):
                part_pid = part.get("persistentId", "")
                landed_in = after_parts.get(part_pid)
                if landed_in:
                    destinations[landed_in] = destinations.get(landed_in, 0) + 1

        if not destinations:
            # Landed, recovered or blown up — the observer never learns which,
            # because from a tracking station all three look the same.
            events.append(Event(contact.contact_id, LOST, window,
                                detail="contact lost"))
            continue

        winner = max(destinations, key=destinations.get)
        partner = next((c for c in catalogue.contacts.values()
                        if c.target_pid == winner), None)
        if partner is not None and (visible is None or winner in visible):
            events.append(Event(contact.contact_id, DOCKED, window,
                                detail=f"docked with {partner.display_name()}",
                                partner=partner.contact_id))
        else:
            events.append(Event(contact.contact_id, LOST, window,
                                detail="contact lost"))

    # Pieces that came off something we were watching. Only a vessel that
    # did not exist last week can be a piece: one that did is a craft the
    # contact docked with, and calling that a split would invent an event
    # and lose the real one.
    before_ids = set(before_by_id)
    for vessel in after:
        vessel_pid = vessel.get("persistentId", "")
        if not vessel_pid or vessel_pid in known or vessel_pid in before_ids:
            continue
        sources: dict[str, int] = {}
        for part in vessel.get_children("PART"):
            came_from = before_parts.get(part.get("persistentId", ""))
            if came_from and came_from in known:
                sources[came_from] = sources.get(came_from, 0) + 1
        if not sources:
            continue
        origin = known[max(sources, key=sources.get)]
        events.append(Event(origin.contact_id, SPLIT, (origin.observed_ut, ut),
                            detail=f"something came off {origin.display_name()}"))

    return events
