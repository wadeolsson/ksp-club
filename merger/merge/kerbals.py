"""
Kerbal roster merging and deduplication.

Not every Kerbal needs to exist in every player's save, and merging the ones
that do not is what used to make rosters grow without bound.

A Kerbal's ``type`` says which group it belongs to:

``Crew``       hired crew. May be sitting aboard a vessel that other players can
               see in the tracking station, so every save needs a roster entry
               for them or the vessel's crew reference dangles. **Shared.**
``Applicant``  the Astronaut Complex candidate pool. KSP regenerates these
               locally and every save draws from the same name generator, so
               they collide constantly and the collisions mean nothing. They are
               nobody else's business. **Kept local to their owner.**
``Unowned``    contract and rescue Kerbals, generated locally against that
               player's own contracts. **Kept local to their owner.**

Renaming is a last resort for a real collision between two players' crew. It is
owner-scoped and idempotent — "Bob Kerman" becomes "Bob Kerman (kent)", which
survives the next merge unchanged. The old scheme appended a counter to
whatever name arrived, and because each merge reads the previous merge's output,
names ratcheted: Kerman → Kerman1 → Kerman11 → Kerman111.
"""

from __future__ import annotations

import re

from merger.sfs.parser import Node
from merger.merge.layers import PlayerContribution, STOCK_KERBALS


# Types that must appear in every player's save.
SHARED_TYPES = {"Crew"}

# Types that stay with their owner and are never copied to anyone else.
LOCAL_TYPES = {"Applicant", "Unowned"}

# A name the old renaming scheme produced: a base name plus trailing digits.
_RATCHETED = re.compile(r"^(?P<base>.+?)(?P<suffix>\d+)$")


def get_stock_kerbals(game: Node) -> list[Node]:
    """
    Extract the stock/base-game Kerbals from a GAME node.
    These come from the universal state (taken from the max-UT submission).
    """
    roster = game.get_child("ROSTER")
    if roster is None:
        return []
    return [
        k for k in roster.get_children("KERBAL")
        if k.get("name", "") in STOCK_KERBALS
    ]


def merge_kerbals(
    contributions: list[PlayerContribution],
    stock_kerbals: list[Node],
) -> tuple[list[Node], list[str]]:
    """
    Build the roster shared by every player: stock Kerbals plus all players'
    crew, deduplicated by name.

    Applicants and contract Kerbals are deliberately left out — they belong to
    whoever generated them. Use roster_for() to assemble one player's full
    roster.

    Returns:
        (shared_kerbal_nodes, warnings)
    """
    roster: dict[str, Node] = {}
    warnings: list[str] = []

    for k in stock_kerbals:
        roster[k.get("name", "")] = k

    for contrib in contributions:
        for kerbal in contrib.kerbals:
            if kerbal.get("type", "") not in SHARED_TYPES:
                continue

            name = kerbal.get("name", "")
            if not name:
                continue

            if name not in roster:
                roster[name] = kerbal
                continue

            # A genuine collision between two players' crew.
            new_name = _unique_name(name, roster, contrib.player_id)
            if new_name == name:
                continue

            kerbal.set("name", new_name)
            _follow_rename(contrib, name, new_name)
            warnings.append(
                f"Kerbal name conflict: '{name}' "
                f"(player '{contrib.player_id}') renamed to '{new_name}'"
            )
            roster[new_name] = kerbal

    return list(roster.values()), warnings


def roster_for(
    player_id: str,
    contributions: list[PlayerContribution],
    shared: list[Node],
    needed_names: set[str] | None = None,
) -> list[Node]:
    """
    Assemble one player's roster: everything they own, plus the shared crew of
    everyone else.

    Mirrors how vessels are handled — your own in full, other people's only so
    far as you need to see them.

    Under fog of war, pass `needed_names`: the rival crew that must be present
    because they are aboard a vessel this player can actually see in full. The
    rest are dropped, because a roster listing every Kerbal in the club tells
    you how big each programme is and who is flying this week — which is
    exactly the sort of thing a telescope is supposed to charge you for.
    """
    own = next((c for c in contributions if c.player_id == player_id), None)
    result: list[Node] = []
    seen: set[str] = set()

    if own is not None:
        for kerbal in own.kerbals:
            name = kerbal.get("name", "")
            if name and name not in seen:
                seen.add(name)
                result.append(kerbal)

    for kerbal in shared:
        name = kerbal.get("name", "")
        if not name or name in seen:
            continue
        if needed_names is not None and name not in needed_names:
            continue
        seen.add(name)
        result.append(kerbal)

    return result


def crew_aboard(vessels: list[Node]) -> set[str]:
    """
    Every Kerbal named by a crew assignment in these vessel nodes.

    A save that references a Kerbal it does not list is a broken save, so this
    is what the roster must contain at minimum.
    """
    names: set[str] = set()
    for vessel in vessels:
        for part in vessel.get_children("PART"):
            for name in part.get_all("crew"):
                name = name.strip()
                if name:
                    names.add(name)
    return names


def prune_ratcheted_applicants(
    contributions: list[PlayerContribution],
) -> list[str]:
    """
    Clean up the damage the old renaming scheme left behind.

    Removes an Applicant named like "Phoebe Kerman11" when "Phoebe Kerman" is
    already in the same player's roster. Safe to do: the applicant pool is a
    list of candidates KSP regenerates on its own, so dropping duplicates costs
    the player nothing. Crew and contract Kerbals are never touched, because
    their names are referenced elsewhere in the save.

    Mutates each contribution's kerbal list. Returns a list of report strings.
    """
    messages: list[str] = []

    for contrib in contributions:
        by_name = {k.get("name", "") for k in contrib.kerbals}
        kept: list[Node] = []
        dropped = 0

        for kerbal in contrib.kerbals:
            name = kerbal.get("name", "")
            if kerbal.get("type", "") == "Applicant":
                match = _RATCHETED.match(name)
                if match and match.group("base") in by_name:
                    dropped += 1
                    continue
            kept.append(kerbal)

        if dropped:
            contrib.kerbals = kept
            messages.append(
                f"{contrib.player_id}: removed {dropped} duplicate applicant(s) "
                "left over from the old renaming scheme."
            )

    return messages


def _follow_rename(contrib: PlayerContribution, old: str, new: str) -> None:
    """
    Point the owner's OWNED_KERBALS entry at the new name.

    That list keys on name, so a rename would otherwise leave a dangling entry
    that claims whoever holds the old name at the next merge.
    """
    scenario = contrib.scenarios.get("KSPClubScenario")
    if scenario is None:
        return

    block = scenario.get_child("OWNED_KERBALS")
    if block is None:
        return

    for pair in block.values:
        if len(pair) == 2 and pair[1] == old:
            pair[1] = new


def _unique_name(base: str, existing: dict[str, object], owner_id: str) -> str:
    """
    An owner-scoped name that does not collide.

    Idempotent: if `base` is already this owner's scoped form, it is returned
    unchanged, so re-merging the same save does not rename anything again.
    """
    scoped = f"{base} ({owner_id})"
    if base.endswith(f" ({owner_id})"):
        return base
    if scoped not in existing:
        return scoped

    i = 2
    while f"{base} ({owner_id} {i})" in existing:
        i += 1
    return f"{base} ({owner_id} {i})"
