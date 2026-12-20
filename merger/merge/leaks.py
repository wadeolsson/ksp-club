"""
What does each player's output actually give away?

Fog of war is not enforced by the plugin or by good manners. It is enforced by
what the merger writes into each save. So the only honest test of it is to
read the written output back and ask, for every name in it: is this recipient
entitled to know that?

Today the answer is "no, and there are hundreds of them" — every player's save
carries every rival vessel at full detail. That is the state Phase 1 exists to
fix, and this module is how you watch the number fall. Run it after a merge:

    ksp-club leaks            # report
    ksp-club leaks --strict   # exit 1 if anything leaks (for CI, after Phase 1)

A leak here is not a bug in the merge. It is the merge working as currently
designed, measured.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from merger.intel import catalogue as cat
from merger.intel.projection import CONTACT_PART_PREFIX
from merger.merge.visibility import Relations, can_hear
from merger.sfs.parser import Node


# What a recipient may see about a rival, by category.
VESSEL   = "vessel"
KERBAL   = "kerbal"
NEWS     = "news"
FLAG     = "flag"
SCENARIO = "scenario"

# Scenario blocks that carry free text and cross-references, and so can name
# a rival without any vessel node being involved.
#
#   KSPClubScenario — tanker configs name vessels and carry prices;
#                     transactions name both parties; trades name craft.
#   ContractSystem  — rescue contracts name a Kerbal and a vessel, and
#                     several contract types quote them back in prose.
SCANNED_SCENARIOS: tuple[str, ...] = ("KSPClubScenario", "ContractSystem")

# Short strings match everything. A token has to be distinctive to be worth
# hunting for, or the audit drowns in false positives.
MIN_TOKEN_LENGTH = 5

# A node the merger wrote as a contact carries this. Its presence is a claim
# about how much was stripped, and the audit checks the claim rather than
# trusting it.
INTEL_STAMP = "KSPCLUB_INTEL"


def secrets_of(contributions, players: list[dict] | None = None) -> dict[str, set[str]]:
    """
    The words that belong to each player: their craft, their crew, their
    agency.

    These are what the audit hunts for in places that have no business
    carrying them. Built from the submissions rather than the outputs,
    because the outputs are the thing under test.
    """
    out: dict[str, set[str]] = {}
    for contrib in contributions:
        tokens: set[str] = set()
        for vessel in contrib.vessels:
            tokens.add(vessel.get("name", ""))
        for kerbal in contrib.kerbals:
            tokens.add(kerbal.get("name", ""))
        out[contrib.player_id] = {
            tok for tok in tokens if len(tok) >= MIN_TOKEN_LENGTH
        }
    for player in (players or []):
        agency = player.get("agencyName", "")
        if len(agency) >= MIN_TOKEN_LENGTH:
            out.setdefault(player["id"], set()).add(agency)
    return out


def _text_of(node: Node) -> str:
    """Every value in a subtree, flattened, for substring hunting."""
    chunks: list[str] = []
    stack = [node]
    while stack:
        current = stack.pop()
        for _, value in current.values:
            if value:
                chunks.append(value)
        stack.extend(current.children)
    return "\n".join(chunks)


def _plaque_text(vessel: Node) -> list[str]:
    out: list[str] = []
    for part in vessel.get_children("PART"):
        for module in part.get_children("MODULE"):
            for field in ("PlaqueText", "placedBy"):
                value = module.get(field, "")
                if value:
                    out.append(f"{field}={value}")
    return out


def _mask(text: str, own: set[str]) -> str:
    """
    Blank out the names the recipient is entitled to, before hunting.

    The merger renames a Kerbal that collides with a rival's: Ed's own
    "Kent Kerman" becomes "Kent Kerman (ed)". Search that for Kent's secrets
    as raw substrings and it matches — Ed's own Kerbal reported as Kent's,
    every week from the second merge onwards, because the renamed form only
    reaches the audit after one round trip through a submission.

    Dropping the token from the forbidden set would be the wrong fix: Kent
    could still own a "Hermes" while Ed owns a "Hermes II", and a genuine
    mention of Kent's would then go unseen. Masking is narrower. It removes
    the occurrences that are explained and leaves every other one standing.
    """
    for token in sorted(own, key=len, reverse=True):
        if token:
            text = text.replace(token, "\x00")
    return text


def _hits(text: str, forbidden: set[str]) -> set[str]:
    return {token for token in forbidden if token in text}


def _owner_of(token: str, secrets: dict[str, set[str]]) -> str:
    for owner, tokens in secrets.items():
        if token in tokens:
            return owner
    return "unknown"


def _earned_names(game: Node) -> set[str]:
    """
    Names the recipient legitimately holds, because a contact they earned
    carries them. Identifying a craft is the point of tier 2; finding its
    name quoted in a contract afterwards is not a second leak.
    """
    flightstate = game.get_child("FLIGHTSTATE")
    if flightstate is None:
        return set()
    earned: set[str] = set()
    for vessel in flightstate.get_children("VESSEL"):
        stamp = vessel.get_child(INTEL_STAMP)
        if stamp is None:
            continue
        try:
            tier = int(stamp.get("tier", "1"))
        except ValueError:
            continue
        if tier >= cat.TIER_IDENTIFIED:
            earned.add(vessel.get("name", ""))
            for part in vessel.get_children("PART"):
                for crew in part.get_all("crew"):
                    earned.add(crew.strip())
    earned.discard("")
    return earned


def _contact_violations(vessel: Node, tier: int) -> list[str]:
    """
    Does this node actually honour the tier it claims?

    This is the check worth having. A contact that was supposed to be stripped
    and was not is a silent leak: it looks right in the catalogue, it looks
    right in the merge log, and the player can read the crew manifest.
    """
    problems: list[str] = []
    parts = vessel.get_children("PART")

    if tier <= cat.TIER_DETECTED:
        if len(parts) != 1:
            problems.append(f"{len(parts)} parts (tier 1 allows 1)")
        elif not parts[0].get("name", "").startswith(CONTACT_PART_PREFIX):
            problems.append(f"real part {parts[0].get('name')!r}")
        if vessel.get("agencyName", ""):
            problems.append("agency name")

    if tier <= cat.TIER_IDENTIFIED:
        if any(p.get("crew", "") for p in parts):
            problems.append("crew manifest")
        plaque = _plaque_text(vessel)
        if plaque:
            problems.append("plaque " + "; ".join(plaque))
        for part in parts:
            for resource in part.get_children("RESOURCE"):
                try:
                    if float(resource.get("amount", "0")) > 0:
                        problems.append(f"{resource.get('name')} level")
                        break
                except ValueError:
                    pass
            else:
                continue
            break

    return problems


@dataclass
class Exposure:
    """One fact in one player's output that belongs to somebody else."""
    recipient: str
    subject:   str     # the player it exposes
    kind:      str     # VESSEL | KERBAL | NEWS
    detail:    str     # vessel name, Kerbal name, or news text

    def __str__(self) -> str:
        return f"{self.recipient} ← {self.subject}: {self.kind} {self.detail!r}"


@dataclass
class LeakReport:
    leaked:    list[Exposure] = field(default_factory=list)
    permitted: list[Exposure] = field(default_factory=list)

    @property
    def clean(self) -> bool:
        return not self.leaked

    def by_recipient(self) -> dict[str, list[Exposure]]:
        out: dict[str, list[Exposure]] = {}
        for e in self.leaked:
            out.setdefault(e.recipient, []).append(e)
        return out

    def counts(self) -> dict[tuple[str, str, str], int]:
        """(recipient, subject, kind) → how many."""
        out: dict[tuple[str, str, str], int] = {}
        for e in self.leaked:
            key = (e.recipient, e.subject, e.kind)
            out[key] = out.get(key, 0) + 1
        return out


def audit(
    outputs: dict[str, Node],
    players: list[dict] | None = None,
    relations: Relations | None = None,
    feeds: dict[str, dict] | None = None,
    knowledge: dict[str, set] | None = None,
    secrets: dict[str, set[str]] | None = None,
) -> LeakReport:
    """
    Scan each rebuilt save (and optionally each news feed) for facts the
    recipient should not hold.

    `outputs` maps player id to their rebuilt save root. Entitlement to another
    agency's vessels and crew requires *mutual* friendship: a one-way
    declaration shares your own programme, it does not open theirs.
    """
    relations = relations or Relations()
    known_ids = set(outputs) | {p["id"] for p in (players or [])}
    report = LeakReport()

    for recipient, root in outputs.items():
        game = root.get_child("GAME")
        if game is None:
            continue

        entitled = relations.mutually_friendly

        flightstate = game.get_child("FLIGHTSTATE")
        if flightstate is not None:
            for vessel in flightstate.get_children("VESSEL"):
                owner = vessel.get("playerID", "")
                name  = vessel.get("name", "(unnamed)")
                stamp = vessel.get_child(INTEL_STAMP)

                # A ghost is checked even though it names no owner: an
                # unstripped contact is the worst kind of leak, because
                # everything about it looks deliberate.
                if stamp is None:
                    if not owner or owner == recipient or owner not in known_ids:
                        continue

                if stamp is not None:
                    # An earned contact. Permitted only if it was really
                    # stripped to the tier it claims.
                    try:
                        tier = int(stamp.get("tier", "1"))
                    except ValueError:
                        tier = 1
                    problems = _contact_violations(vessel, tier)
                    if problems:
                        report.leaked.append(Exposure(
                            recipient, owner or "unknown", VESSEL,
                            f"{name} (tier {tier} contact still carries "
                            f"{', '.join(problems)})",
                        ))
                    else:
                        report.permitted.append(
                            Exposure(recipient, owner or "unknown", VESSEL, name))
                    continue

                exposure = Exposure(recipient, owner, VESSEL, name)
                bucket = report.permitted if entitled(recipient, owner) else report.leaked
                bucket.append(exposure)

        roster = game.get_child("ROSTER")
        if roster is not None:
            for kerbal in roster.get_children("KERBAL"):
                owner = kerbal.get("playerID", "")
                if not owner or owner == recipient or owner not in known_ids:
                    continue
                exposure = Exposure(recipient, owner, KERBAL,
                                    kerbal.get("name", "(unnamed)"))
                bucket = report.permitted if entitled(recipient, owner) else report.leaked
                bucket.append(exposure)

    # --- channels that carry names rather than vessel nodes ---
    #
    # Hiding a rival's craft is pointless if a rescue contract names its
    # pilot or a tanker config quotes their price list. These blocks are
    # per-player and so look safe, but they are full of cross-references.
    if secrets:
        for recipient, root in outputs.items():
            game = root.get_child("GAME")
            if game is None:
                continue

            forbidden = set()
            for owner, tokens in secrets.items():
                if owner == recipient or relations.mutually_friendly(recipient, owner):
                    continue
                forbidden |= tokens
            own = secrets.get(recipient, set()) | _earned_names(game)
            forbidden -= own
            # Enforced here as well as in secrets_of: a short token matches
            # half the save, and a noisy audit is one nobody reads.
            forbidden = {tok for tok in forbidden if len(tok) >= MIN_TOKEN_LENGTH}
            if not forbidden:
                continue

            flightstate = game.get_child("FLIGHTSTATE")
            if flightstate is not None:
                for vessel in flightstate.get_children("VESSEL"):
                    if vessel.get("type", "") != "Flag":
                        continue
                    text = _mask(_text_of(vessel), own)
                    for found in sorted(_hits(text, forbidden)):
                        report.leaked.append(Exposure(
                            recipient, _owner_of(found, secrets), FLAG,
                            f"{vessel.get('name', '(unnamed)')} names {found!r}",
                        ))

            for scenario in game.get_children("SCENARIO"):
                name = scenario.get("name", "")
                if name not in SCANNED_SCENARIOS:
                    continue
                text = _mask(_text_of(scenario), own)
                for found in sorted(_hits(text, forbidden)):
                    report.leaked.append(Exposure(
                        recipient, _owner_of(found, secrets), SCENARIO,
                        f"{name} names {found!r}",
                    ))

    for recipient, feed in (feeds or {}).items():
        for event in feed.get("events", []):
            subject = event.get("subject") or event.get("player") or ""
            if not subject or subject == recipient:
                continue
            exposure = Exposure(recipient, subject, NEWS, event.get("text", ""))
            if can_hear(event, recipient, relations, knowledge):
                report.permitted.append(exposure)
            else:
                report.leaked.append(exposure)

    return report
