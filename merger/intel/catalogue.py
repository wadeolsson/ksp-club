"""
What one player knows about everybody else's hardware.

A *contact* is one rival vessel as one player understands it: where it was,
when they last looked, and how much detail they got. The merger owns every
catalogue; a player's save is written from their own catalogue and nothing
else.

Two numbers do all the work.

  * `tier` — how much is known. Cumulative: 1 says something is there, 2 says
    what it is, 3 says what it is doing.
  * `observed_ut` — when it was last known. This is the whole mechanic. A
    contact is not hidden, it is *old*, and KSP will happily fly the stale
    orbit forward as if nothing had changed. If the target burned, the ghost
    is wrong, and the player has no way to know until they look again.

Tiers only ever go up within a merge. Knowledge is not forgotten when a sensor
misses a pass — it just gets older, which is punishment enough.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path


# --- tiers ---------------------------------------------------------------

TIER_UNKNOWN    = 0   # absent from your save entirely
TIER_DETECTED   = 1   # an orbit and a size class; "Contact 7"
TIER_IDENTIFIED = 2   # name, owner, type, rough configuration
TIER_INSPECTED  = 3   # parts, crew, resources

MAX_TIER = TIER_INSPECTED

TIER_NAMES: dict[int, str] = {
    TIER_UNKNOWN:    "Unknown",
    TIER_DETECTED:   "Detected",
    TIER_IDENTIFIED: "Identified",
    TIER_INSPECTED:  "Inspected",
}


# --- size classes --------------------------------------------------------
#
# Radar gives you a cross-section, not a photograph, so a tier 1 contact is
# only ever a size. Real RCS arrives with the plugin's KSPCLUB_RCS in Phase 3;
# until then part count stands in for it, which is crude but monotonic and
# good enough to tell a cubesat from a station.

SIZE_CLASSES: tuple[str, ...] = ("S", "M", "L", "XL")

_PART_COUNT_BANDS: tuple[tuple[int, str], ...] = (
    (5,  "S"),
    (20, "M"),
    (60, "L"),
)

_RCS_BANDS: tuple[tuple[float, str], ...] = (
    (5.0,   "S"),
    (25.0,  "M"),
    (100.0, "L"),
)


def size_class(part_count: int = 0, rcs: float | None = None) -> str:
    """
    Which size band a contact falls in.

    Prefers a real radar cross-section when the plugin has written one.
    """
    bands = _RCS_BANDS if rcs is not None else _PART_COUNT_BANDS
    value = rcs if rcs is not None else part_count
    for threshold, name in bands:
        if value < threshold:
            return name
    return "XL"


# --- contacts ------------------------------------------------------------

@dataclass
class Contact:
    """One rival vessel, as one player understands it."""
    contact_id:  str
    target_pid:  str
    owner:       str
    tier:        int   = TIER_DETECTED
    observed_ut: float = 0.0
    source:      str   = ""
    owner_known: bool  = False
    body:        str   = ""
    situation:   str   = ""
    orbit:       dict  = field(default_factory=dict)
    size_class:  str   = "M"
    name:        str   = ""
    label:       str   = ""
    events:      list  = field(default_factory=list)
    products:    list  = field(default_factory=list)
    watched:     bool  = False

    def age(self, now_ut: float) -> float:
        """Seconds of game time since this was last observed."""
        return max(0.0, now_ut - self.observed_ut)

    def knows_owner(self) -> bool:
        """
        Agency is a tier 2 fact. A radar blip has no flag painted on it,
        unless ELINT attributed the transmitter.
        """
        return self.owner_known or self.tier >= TIER_IDENTIFIED

    def display_name(self) -> str:
        return self.name if self.tier >= TIER_IDENTIFIED and self.name else self.label

    # --- serialisation ---

    def to_json(self) -> dict:
        return {
            "targetPid":   self.target_pid,
            "owner":       self.owner,
            "ownerKnown":  self.owner_known,
            "tier":        self.tier,
            "observedUT":  self.observed_ut,
            "source":      self.source,
            "body":        self.body,
            "situation":   self.situation,
            "orbit":       dict(self.orbit),
            "sizeClass":   self.size_class,
            "name":        self.name,
            "label":       self.label,
            "events":      list(self.events),
            "products":    list(self.products),
            "watched":     self.watched,
        }

    @classmethod
    def from_json(cls, contact_id: str, data: dict) -> "Contact":
        return cls(
            contact_id  = contact_id,
            target_pid  = str(data.get("targetPid", "")),
            owner       = data.get("owner", ""),
            owner_known = bool(data.get("ownerKnown", False)),
            tier        = int(data.get("tier", TIER_DETECTED)),
            observed_ut = float(data.get("observedUT", 0.0)),
            source      = data.get("source", ""),
            body        = data.get("body", ""),
            situation   = data.get("situation", ""),
            orbit       = dict(data.get("orbit") or {}),
            size_class  = data.get("sizeClass", "M"),
            name        = data.get("name", ""),
            label       = data.get("label", ""),
            events      = list(data.get("events") or []),
            products    = list(data.get("products") or []),
            watched     = bool(data.get("watched", False)),
        )


# --- catalogues ----------------------------------------------------------

@dataclass
class Catalogue:
    """Everything one player knows. Owned by the merger, never by the plugin."""
    player:              str
    contacts:            dict[str, Contact] = field(default_factory=dict)
    dossiers:            list[str]          = field(default_factory=list)
    next_contact_number: int                = 1

    # --- lookup ---

    def by_target(self, target_pid: str) -> Contact | None:
        for contact in self.contacts.values():
            if contact.target_pid == target_pid:
                return contact
        return None

    def visible_at(self, ut: float) -> list[Contact]:
        """
        Contacts this player could already have made by `ut`.

        A player behind in subspace time has not taken next week's photograph
        yet, so a later observation must not appear in their save. Without
        this, the two staleness clocks — subspace time and observation age —
        stack, and a player sees a contact observed in their own future.
        """
        return [c for c in self.contacts.values() if c.observed_ut <= ut]

    # --- updating ---

    def observe(
        self,
        target_pid: str,
        owner: str,
        tier: int,
        ut: float,
        source: str,
        *,
        name: str = "",
        body: str = "",
        situation: str = "",
        orbit: dict | None = None,
        size: str = "M",
        owner_known: bool = False,
    ) -> tuple[Contact, bool]:
        """
        Record a successful observation. Returns (contact, is_new).

        Tiers ratchet: a radar pass over a vessel you have already
        photographed refreshes where it is without forgetting what it is.
        Position is always refreshed, because a newer fix is a newer fix.
        """
        tier = max(TIER_DETECTED, min(MAX_TIER, tier))
        contact = self.by_target(target_pid)
        is_new  = contact is None

        if contact is None:
            number  = self.next_contact_number
            self.next_contact_number += 1
            contact = Contact(
                contact_id = f"c-{number:04d}",
                target_pid = target_pid,
                owner      = owner,
                label      = f"Contact {number}",
            )
            self.contacts[contact.contact_id] = contact

        if ut >= contact.observed_ut:
            contact.observed_ut = ut
            contact.source      = source
            contact.body        = body
            contact.situation   = situation
            contact.size_class  = size
            if orbit is not None:
                contact.orbit = dict(orbit)

        contact.tier        = max(contact.tier, tier)
        contact.owner_known = contact.owner_known or owner_known or tier >= TIER_IDENTIFIED
        if tier >= TIER_IDENTIFIED and name:
            contact.name = name

        return contact, is_new

    # --- persistence ---

    def to_json(self) -> dict:
        return {
            "player":   self.player,
            "contacts": {cid: c.to_json() for cid, c in sorted(self.contacts.items())},
            "dossiers": sorted(self.dossiers),
            "nextContactNumber": self.next_contact_number,
        }

    @classmethod
    def from_json(cls, data: dict) -> "Catalogue":
        contacts = {
            cid: Contact.from_json(cid, cdata)
            for cid, cdata in (data.get("contacts") or {}).items()
        }
        return cls(
            player   = data.get("player", ""),
            contacts = contacts,
            dossiers = list(data.get("dossiers") or []),
            next_contact_number = int(data.get("nextContactNumber", len(contacts) + 1)),
        )

    @classmethod
    def load(cls, path: str | Path, player: str = "") -> "Catalogue":
        """A missing catalogue is an empty one: a new player knows nothing."""
        path = Path(path)
        if not path.exists():
            return cls(player=player)
        with open(path, encoding="utf-8") as f:
            cat = cls.from_json(json.load(f))
        if player and not cat.player:
            cat.player = player
        return cat

    def write(self, path: str | Path) -> None:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(self.to_json(), f, indent=2)
            f.write("\n")
