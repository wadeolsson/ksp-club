"""
Who is allowed to hear what.

The club's news feed used to go out identically to everyone, which announced
each launch, orbit and landing to the whole universe. That gives away for free
exactly what a detection sensor is supposed to earn, so fog of war is dead
before the first radar dish exists.

This module answers one question: for a given event about player X, does
player P get to hear about it? Two things can grant that.

  * Diplomacy. The *owner* decides who hears about their programme. If X has
    declared Friendly toward P, P hears about X's vessels. That is deliberately
    one-way: declaring friendship is an act of disclosure, not a demand for it,
    which is what gives a player a reason to ask for reciprocity.

  * Knowledge. P observed the vessel this merge, so withholding the news would
    be pointless — they can already see the contact in their save. The
    catalogue does not exist yet (Phase 1), so this arrives as an injectable
    hook rather than an assumption.

Relations are declared per player in the plugin and echoed into each save's
KSPClubScenario as DECLARED_RELATIONS. The merger only reads them.
"""

from __future__ import annotations

from typing import Iterable, Mapping


FRIENDLY = "Friendly"
NEUTRAL  = "Neutral"
HOSTILE  = "Hostile"

VALID_STANCES: frozenset[str] = frozenset({FRIENDLY, NEUTRAL, HOSTILE})

# Event visibility classes.
PUBLIC     = "public"      # everyone hears it, always
OBSERVABLE = "observable"  # only those who own it, are told, or saw it

VISIBILITIES: frozenset[str] = frozenset({PUBLIC, OBSERVABLE})


class Relations:
    """
    Declared diplomatic stances, as read from the players' own saves.

    `declared[x][p]` is the stance X has declared toward P. An absent entry is
    Neutral, and everyone is Friendly toward themselves.
    """

    def __init__(self, declared: Mapping[str, Mapping[str, str]] | None = None):
        self._declared: dict[str, dict[str, str]] = {
            owner: {
                target: stance
                for target, stance in stances.items()
                if stance in VALID_STANCES
            }
            for owner, stances in (declared or {}).items()
        }

    # --- construction ---

    @classmethod
    def from_contributions(cls, contributions: Iterable) -> "Relations":
        """
        Read DECLARED_RELATIONS out of each player's KSPClubScenario.

        A player who has never opened the Relations dialog contributes nothing,
        which reads as Neutral toward everybody — the right default.
        """
        declared: dict[str, dict[str, str]] = {}
        for contrib in contributions:
            scenario = contrib.scenarios.get("KSPClubScenario")
            if scenario is None:
                continue
            block = scenario.get_child("DECLARED_RELATIONS")
            if block is None:
                continue
            stances: dict[str, str] = {}
            for key, value in block.values:
                value = value.strip()
                if key and value in VALID_STANCES and key != contrib.player_id:
                    stances[key] = value
            if stances:
                declared[contrib.player_id] = stances
        return cls(declared)

    # --- queries ---

    def stance(self, owner: str, toward: str) -> str:
        """What `owner` has declared about `toward`."""
        if owner == toward:
            return FRIENDLY
        return self._declared.get(owner, {}).get(toward, NEUTRAL)

    def discloses_to(self, owner: str, other: str) -> bool:
        """Does `owner` share their programme's news with `other`?"""
        return self.stance(owner, other) == FRIENDLY

    def mutually_friendly(self, a: str, b: str) -> bool:
        """
        Both sides have declared Friendly. Full vessel truth needs this; news
        disclosure does not, because the owner alone decides what they share.
        """
        return self.discloses_to(a, b) and self.discloses_to(b, a)

    def as_dict(self) -> dict[str, dict[str, str]]:
        return {owner: dict(st) for owner, st in self._declared.items()}

    def __bool__(self) -> bool:
        return bool(self._declared)

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"Relations({self._declared!r})"


def can_hear(
    event: Mapping,
    recipient: str,
    relations: Relations,
    knowledge: Mapping[str, set] | None = None,
) -> bool:
    """
    May `recipient` be told about `event`?

    Public events always pass. An observable event passes when the recipient
    owns the subject, the subject discloses to them, or they observed the
    vessel this merge.

    An observable event with no subject has nobody to protect, so it passes —
    failing open here is right, because the alternative is silently dropping
    club announcements that were simply never classified.
    """
    if event.get("visibility", PUBLIC) == PUBLIC:
        return True

    subject = event.get("subject") or event.get("player") or ""
    if not subject or subject == recipient:
        return True

    if relations.discloses_to(subject, recipient):
        return True

    if knowledge:
        seen = knowledge.get(recipient)
        vessel_id = event.get("vesselId")
        if seen and vessel_id and vessel_id in seen:
            return True

    return False


def filter_news(
    news: Mapping,
    recipient: str,
    relations: Relations,
    knowledge: Mapping[str, set] | None = None,
) -> dict:
    """One player's copy of the week's news."""
    return {
        **{k: v for k, v in news.items() if k != "events"},
        "events": [
            dict(e) for e in news.get("events", [])
            if can_hear(e, recipient, relations, knowledge)
        ],
    }


def public_news(news: Mapping) -> dict:
    """
    The feed safe to post in a shared channel (the Discord webhook).

    Hall of Fame firsts stay here on purpose: claiming the first Mun landing is
    a deliberate announcement, and it is the best part of the week.
    """
    return {
        **{k: v for k, v in news.items() if k != "events"},
        "events": [
            dict(e) for e in news.get("events", [])
            if e.get("visibility", PUBLIC) == PUBLIC
        ],
    }


def split_news(
    news: Mapping,
    player_ids: Iterable[str],
    relations: Relations,
    knowledge: Mapping[str, set] | None = None,
) -> dict[str, dict]:
    """Per-recipient feeds, keyed by player id."""
    return {
        pid: filter_news(news, pid, relations, knowledge)
        for pid in player_ids
    }
