"""
Writing each player's catalogue into their save.

This is where fog of war actually happens. Everything else — sensors, tiers,
observation logs — only decides what the catalogue says. This module decides
what KSP is handed, and KSP cannot show a player a vessel that is not in
their file.

The three rules:

  * You always see your own fleet, in full.
  * You see a mutual friend's fleet, in full and current. One-way friendship
    is not enough; disclosure of *news* is a gift you can give alone, but
    handing over live positions takes a treaty.
  * You see everybody else only as contacts, at the tier you earned and the
    epoch you earned it at. No contact means the vessel is simply absent.

A tier 1 contact is a real vessel node, which is the trick that makes this
cheap: KSP propagates the stale orbit forward on its own, so a ghost that
coasted is exactly right and a ghost that burned is exactly as wrong as the
player deserves. Nothing has to simulate anything.
"""

from __future__ import annotations

import copy

from merger.intel import catalogue as cat
from merger.merge.visibility import Relations
from merger.sfs.parser import Node


# The config-only placeholder parts a tier 1 contact is built from — one per
# size class, because size is the one thing a radar return does tell you.
CONTACT_PART_PREFIX = "KSPClub.Contact"


def contact_part(size: str) -> str:
    return CONTACT_PART_PREFIX + (size if size in cat.SIZE_CLASSES else "M")

# Structural fields a placeholder part keeps from the real root part, so the
# node stays valid without describing the hardware.
_PART_KEEP: tuple[str, ...] = (
    "cid", "uid", "mid", "persistentId", "launchID", "parent",
    "position", "rotation", "mirror", "istg", "resPri", "dstg",
    "sqor", "sepI", "sidx", "attm", "temp", "expt", "state", "flag",
)

# Whose it is, is a tier 2 fact. A radar return has no flag painted on it.
#
# playerID goes too, not just the agency name. It is the field the merger
# itself keys ownership off, so leaving it would both tell the player what
# they did not earn and risk the ghost being read back as real hardware if it
# ever returned in a submission.
_VESSEL_STRIP: tuple[str, ...] = ("agencyName", "playerID")

# Children of a VESSEL that a tier 1 contact has no business carrying.
_TIER1_DROP_CHILDREN: frozenset[str] = frozenset({"FLIGHTPLAN", "ACTIONGROUPS"})

# A flag is a vessel, and it is the chattiest one in the game: the plaque
# carries free text the player wrote and the name of the Kerbal who planted
# it. Reading a plaque means standing in front of it, so it is a tier 3 fact
# — which turns "go and photograph their landing site" into a real errand
# with a real payoff, instead of something the save hands over.
_PLAQUE_FIELDS: tuple[str, ...] = ("PlaqueText", "placedBy")


def project(
    player_id: str,
    vessels: list[Node],
    catalogue: cat.Catalogue,
    relations: Relations,
    ut: float,
    known_players: set[str] | None = None,
) -> tuple[list[Node], list[str]]:
    """
    Turn the true vessel list into what one player is allowed to hold.

    `vessels` have already been projected into this player's subspace, so
    their orbits are at `ut`. Contacts overwrite that with the stale elements
    the player actually observed.
    """
    contacts_by_pid = {
        c.target_pid: c for c in catalogue.visible_at(ut)
    }
    out:      list[Node] = []
    warnings: list[str]  = []
    hidden = 0

    for vessel in vessels:
        owner = vessel.get("playerID", "")

        # Unowned world objects — asteroids, leftovers from before the plugin
        # — belong to the shared universe, not to anybody's secrets.
        if not owner or (known_players is not None and owner not in known_players):
            out.append(vessel)
            continue

        if owner == player_id or relations.mutually_friendly(player_id, owner):
            out.append(vessel)
            continue

        contact = contacts_by_pid.get(vessel.get("persistentId", ""))
        if contact is None:
            hidden += 1
            continue

        try:
            out.append(as_contact(vessel, contact))
        except Exception as exc:                      # pragma: no cover
            # A contact that cannot be written is dropped, never leaked.
            hidden += 1
            warnings.append(
                f"could not project {contact.contact_id}: {exc} — hidden instead"
            )

    if hidden:
        warnings.append(f"{hidden} rival vessel(s) below the detection threshold.")
    return out, warnings


def as_contact(vessel: Node, contact: cat.Contact) -> Node:
    """Build the node for one contact at the tier the player earned."""
    clone = copy.deepcopy(vessel)

    if contact.tier >= cat.TIER_INSPECTED:
        _stamp(clone, contact)
        return clone

    if contact.tier == cat.TIER_IDENTIFIED:
        _strip_crew(clone)
        _empty_resources(clone)
        _blank_plaque(clone)
    else:
        _reduce_to_placeholder(clone, contact)

    _apply_observed_orbit(clone, contact)
    _stamp(clone, contact)
    return clone


# ------------------------------------------------------------------ internals

def _stamp(vessel: Node, contact: cat.Contact) -> None:
    """Label the node so the plugin can show age and provenance."""
    existing = vessel.get_child("KSPCLUB_INTEL")
    if existing is not None:
        vessel.children.remove(existing)
    block = Node("KSPCLUB_INTEL")
    block.set("contactId", contact.contact_id)
    block.set("tier", str(contact.tier))
    block.set("observedUT", repr(contact.observed_ut))
    block.set("source", contact.source)
    vessel.children.append(block)

    if not contact.knows_owner():
        for key in _VESSEL_STRIP:
            vessel.remove(key)


def _apply_observed_orbit(vessel: Node, contact: cat.Contact) -> None:
    """
    Replace the true orbit with the one the player last saw.

    The epoch goes with it. That single field is the whole mechanic: KSP flies
    the contact forward from when it was observed, so the error grows exactly
    as fast as the target manoeuvres.
    """
    if not contact.orbit:
        return
    orbit = vessel.get_child("ORBIT")
    if orbit is None:
        orbit = Node("ORBIT")
        vessel.children.append(orbit)
    for key, value in contact.orbit.items():
        orbit.set(key, repr(value) if isinstance(value, float) else str(value))
    orbit.set("EPH", repr(contact.observed_ut))
    vessel.set("lastUT", repr(contact.observed_ut))


def _blank_plaque(vessel: Node) -> None:
    """
    Keep the flag, lose what it says.

    The fields are emptied rather than removed: KSP writes them for every
    flag, and a FlagSite module that has lost them is a shape the game has
    never seen.
    """
    for part in vessel.get_children("PART"):
        for module in part.get_children("MODULE"):
            for field in _PLAQUE_FIELDS:
                if module.get(field, "") != "":
                    module.set(field, "")


def _strip_crew(vessel: Node) -> None:
    """Who is aboard is a tier 3 fact."""
    for part in vessel.get_children("PART"):
        part.remove("crew")


def _empty_resources(vessel: Node) -> None:
    """
    How full the tanks are is a tier 3 fact.

    The resource blocks stay so the craft still reads as the same hardware;
    only the amounts go, which is what a telescope genuinely cannot tell you.
    """
    for part in vessel.get_children("PART"):
        for resource in part.get_children("RESOURCE"):
            resource.set("amount", "0")


def _reduce_to_placeholder(vessel: Node, contact: cat.Contact) -> None:
    """
    Tier 1: an orbit, a size, and nothing else.

    The node keeps its identity fields so KSP loads it happily and so a later
    upgrade to tier 2 lands on the same craft. Everything that describes the
    hardware is replaced by a single placeholder part.
    """
    vessel.set("name", contact.label)
    vessel.set("type", "Unknown")
    vessel.set("root", "0")

    real_parts = vessel.get_children("PART")
    root_part  = real_parts[0] if real_parts else None
    placeholder = _placeholder_part(root_part, contact)

    vessel.children = [
        child for child in vessel.children
        if child.name not in _TIER1_DROP_CHILDREN and child.name != "PART"
    ]
    vessel.children.append(placeholder)


def _placeholder_part(root_part: Node | None, contact: cat.Contact) -> Node:
    """
    One grey box standing in for whatever is really up there.

    Structural ids are carried over from the real root part so the node stays
    internally consistent; nothing describing the hardware comes with them.
    Attachment fields are dropped, because there is nothing left to attach to.
    """
    part = Node("PART")
    part.set("name", contact_part(contact.size_class))
    if root_part is not None:
        for key in _PART_KEEP:
            value = root_part.get(key, "")
            if value != "":
                part.set(key, value)
    part.set("parent", "0")
    part.set("position", "0,0,0")
    part.set("rotation", "0,0,0,1")
    part.set("mirror", "1,1,1")
    part.set("istg", "-1")
    part.set("dstg", "0")
    part.set("sqor", "-1")
    part.set("sidx", "-1")
    part.set("attm", "0")
    part.set("srfN", ", -1")
    part.set("mass", "0.1")
    part.set("sizeClass", contact.size_class)
    for name in ("EVENTS", "ACTIONS", "PARTDATA"):
        part.children.append(Node(name))
    return part
