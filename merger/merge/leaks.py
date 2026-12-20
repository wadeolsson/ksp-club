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
VESSEL = "vessel"
KERBAL = "kerbal"
NEWS   = "news"

# A node the merger wrote as a contact carries this. Its presence is a claim
# about how much was stripped, and the audit checks the claim rather than
# trusting it.
INTEL_STAMP = "KSPCLUB_INTEL"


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
