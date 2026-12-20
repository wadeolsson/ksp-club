"""
Merge builder — orchestrates the merge pipeline.

Pipeline:
  1. Extract PlayerContribution from each submission
  2. Resolve each player's subspace (their own target UT — see merge/subspace.py)
  3. Collect all vessels at their native epochs (check for ownership conflicts)
  4. Merge Kerbal rosters
  5. Apply fuel transactions to the master vessel list
  6. Build universal state at the canonical (leading) UT
  7. Rebuild each player's save, projecting the universe into *their* subspace
  8. Settle fuel transaction funds in the rebuilt saves

Players are no longer dragged to a single canonical UT. Each keeps their own
clock unless they ask to sync forward.
"""

from __future__ import annotations

import copy
from merger.sfs.parser import Node
from merger.intel import baseline
from merger.intel import manoeuvre
from merger.intel import projection as intel_projection
from merger.merge.visibility import Relations
from merger.merge.layers import (
    extract, PlayerContribution, Transaction, DYNAMIC_SCENARIOS, TX_FUEL,
)
from merger.merge.vessels import collect_vessels
from merger.merge.kerbals import (
    merge_kerbals, roster_for, prune_ratcheted_applicants, crew_aboard,
)
from merger.merge import subspace as subspace_mod


def build(
    submissions: dict[str, Node],
    claim_untagged: bool = True,
    allowed_parts: set[str] | None = None,
    sync_config: dict[str, dict] | None = None,
    launch_sites: dict[str, str] | None = None,
    debris_max_age_days: float | None = None,
    catalogues: dict | None = None,
    fog_of_war: bool = False,
    min_delta_v: float = manoeuvre.MIN_REPORTED_DV,
    prior_owners: dict[str, str] | None = None,
    previous_universal: Node | None = None,
    events_out: dict | None = None,
) -> tuple[Node, dict[str, Node], list[str], dict[str, subspace_mod.Subspace]]:
    """
    Run the full merge pipeline.

    Args:
        submissions:    {player_id: parsed ROOT node from their save submission}
        claim_untagged: treat vessels/Kerbals with no playerID as owned by the
                        submitting player (needed before plugin is installed)
        allowed_parts:  if provided, warn about parts not in this set
        sync_config:    {player_id: {"sync": mode, "maxAdvance": seconds}} —
                        per-player subspace sync settings from players.json
        launch_sites:   {player_id: home launch site} — distributed into every
                        rebuilt save so each player's game knows who owns which pad
        debris_max_age_days: how long debris survives before the merger sweeps
                        it up (default DEBRIS_MAX_AGE_DAYS; 0 keeps it forever)
        catalogues:     {player_id: intel.Catalogue} — each player's contacts.
                        Updated in place by the tracking-station sweep.
        prior_owners:   {persistentId: player_id} from the previous universal
                        state — the ownership ledger a submission is checked
                        against, so a doctored save cannot claim a rival craft
        min_delta_v:    smallest burn, in m/s, worth telling an observer about
        fog_of_war:     project rivals through the catalogue instead of handing
                        every player the whole universe. Off keeps the old
                        behaviour exactly, so a club can turn it on for a
                        season and back off again.

    Returns:
        (universal_root, {player_id: rebuilt_save_root}, warnings, subspaces)
    """
    warnings: list[str] = []

    if not submissions:
        raise ValueError("No submissions provided")

    # Step 1 — extract contributions
    contributions: dict[str, PlayerContribution] = {}
    for player_id, root in submissions.items():
        contrib = extract(root, player_id, claim_untagged,
                          prior_owners=prior_owners)
        contributions[player_id] = contrib
        warnings.extend(contrib.warnings)

    # Step 2 — resolve subspaces. Each player gets their own target UT.
    uts = {pid: c.ut for pid, c in contributions.items()}
    subspaces, sync_warnings = subspace_mod.resolve(uts, sync_config)
    warnings.extend(sync_warnings)

    # The canonical UT is still the leading edge — it is what the universal
    # state records, and the base save is taken from whoever is furthest ahead.
    canonical_ut = max(uts.values())
    base_player_id = max(uts, key=lambda pid: uts[pid])
    base_root = submissions[base_player_id]
    base_game = base_root.get_child("GAME")

    # Step 3 — collect vessels at their native epochs. No global advancement:
    # each vessel is projected per-recipient in step 7.
    contrib_list = list(contributions.values())
    all_vessels, vessel_warnings = collect_vessels(contrib_list)
    warnings.extend(vessel_warnings)
    debris_age = (DEBRIS_MAX_AGE_DAYS if debris_max_age_days is None
                  else debris_max_age_days)
    all_vessels, debris_removed = _purge_old_debris(
        all_vessels, canonical_ut, debris_age * KSP_DAY_SECONDS,
    )
    if debris_removed:
        warnings.append(f"Removed {debris_removed} old debris vessel(s) from the universe.")

    # Part validation (optional)
    if allowed_parts:
        from merger.merge.mods import validate_parts
        warnings.extend(validate_parts(contrib_list, allowed_parts))

    # Step 4 — Kerbals. Clean up the old renaming scheme's leftovers first,
    # then build the roster shared by everyone: stock plus all players' crew.
    # Applicants and contract Kerbals stay with their owner (see merge/kerbals).
    warnings.extend(prune_ratcheted_applicants(contrib_list))
    shared_kerbals, kerbal_warnings = merge_kerbals(contrib_list, stock_kerbals=[])
    warnings.extend(kerbal_warnings)

    # Shared world: dynamic scenarios from the most-current submission
    dynamic_scenarios = [
        s for s in base_game.get_children("SCENARIO")
        if s.get("name", "") in DYNAMIC_SCENARIOS
    ]

    # Max launchID across all submissions to prevent ID collisions
    max_launch_id = max(
        _int_val(contributions[pid].game_values, "launchID", 1)
        for pid in contributions
    )

    # Step 5 — drain tanker fuel on the master list, before anything is
    # projected, so every player's copy reflects the sale.
    all_tx: list[Transaction] = []
    for contrib in contributions.values():
        all_tx.extend(contrib.transactions)
    warnings.extend(_apply_tanker_fuel(all_tx, all_vessels))

    # Step 6 — universal state, at the leading edge
    universal_vessels, _ = subspace_mod.project_vessels(all_vessels, canonical_ut)
    universal = _build_universal(
        base_game, canonical_ut, universal_vessels, shared_kerbals,
        dynamic_scenarios, max_launch_id,
    )

    relations = Relations.from_contributions(contrib_list)

    # The world as it stood at the last merge, for following parts between
    # vessels: docking and undocking both look like a contact vanishing, and
    # only the parts say which happened.
    previous_vessels = _previous_vessels(previous_universal)
    # Filled for the caller rather than returned, so adding intelligence to
    # the merge did not change the signature every existing call site uses.
    intel_events: dict[str, list] = events_out if events_out is not None else {}

    # Step 7 — rebuild each player's save inside their own subspace
    rebuilt: dict[str, Node] = {}
    for player_id, contrib in contributions.items():
        sub = subspaces[player_id]
        player_game = submissions[player_id].get_child("GAME")

        projected, proj_warnings = subspace_mod.project_vessels(
            all_vessels, sub.target_ut, horizon=sub.horizon
        )

        # Fog of war: what reaches the save is the player's catalogue, not the
        # universe. Everything above this line is the truth; everything below
        # it is one agency's partial, out-of-date copy.
        if fog_of_war and catalogues is not None:
            catalogue = catalogues.get(player_id)
            if catalogue is not None:
                # Observe first, and observe the universe *as this player's
                # clock sees it*. Sweeping the canonical-UT list instead would
                # hand a player behind in subspace time a contact on a craft
                # that has not launched yet in their own timeline.
                observations = baseline.sweep(
                    contrib, catalogue, projected, sub.target_ut,
                )

                # Detect before applying: the comparison is between what was
                # stored and what was just seen, and applying first would
                # overwrite the evidence with its own conclusion.
                events = []
                for obs in observations:
                    contact = catalogue.by_target(obs.target_pid)
                    if contact is None:
                        continue
                    event = manoeuvre.check_contact(
                        contact, obs.orbit, obs.body, obs.ut,
                        min_delta_v=min_delta_v,
                    )
                    if event is not None:
                        events.append(event)

                visible = {c.target_pid for c in catalogue.contacts.values()}
                events.extend(manoeuvre.check_identity(
                    catalogue, previous_vessels, projected,
                    sub.target_ut, visible,
                ))

                found = baseline.apply(catalogue, observations)
                if found:
                    proj_warnings.append(
                        f"tracking station picked up {len(found)} new contact(s)."
                    )
                for event in events:
                    contact = catalogue.contacts.get(event.contact_id)
                    if contact is not None:
                        contact.events.append(event.to_json())
                intel_events.setdefault(player_id, []).extend(events)
                projected, fog_warnings = intel_projection.project(
                    player_id, projected, catalogue, relations,
                    sub.target_ut, known_players=set(contributions),
                )
                proj_warnings.extend(fog_warnings)

        for w in proj_warnings:
            warnings.append(f"{player_id}: {w}")

        # A rival's crew is only in your roster if you can see them aboard
        # something. Without fog of war everyone shares everything, as before.
        needed = crew_aboard(projected) if fog_of_war else None

        rebuilt[player_id] = _build_player_save(
            contrib, player_game, sub.target_ut,
            projected,
            roster_for(player_id, contrib_list, shared_kerbals, needed),
            dynamic_scenarios, max_launch_id,
        )
        if launch_sites:
            _inject_launch_sites(rebuilt[player_id], launch_sites)
        warnings.extend(_prune_ownership_lists(player_id, rebuilt[player_id]))

    # Step 8 — settle transaction funds in the rebuilt saves
    warnings.extend(_settle_transaction_funds(all_tx, rebuilt))

    # Step 9 — a save that crews a vessel with a Kerbal it does not list is
    # broken, and KSP will quietly eat the reference rather than complain.
    warnings.extend(_check_crew_integrity(rebuilt))

    return universal, rebuilt, warnings, subspaces


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _apply_tanker_fuel(
    all_tx: list[Transaction],
    all_vessels: list[Node],
) -> list[str]:
    """
    Reduce tanker vessel fuel for every transaction, on the master vessel list.

    Runs before per-player projection so that the drained tanker is what gets
    copied into everyone's save.
    """
    messages: list[str] = []
    if not all_tx:
        return messages

    vessels_by_pid: dict[str, Node] = {
        v.get("persistentId"): v for v in all_vessels
        if v.get("persistentId")
    }

    for tx in all_tx:
        if not _tx_valid(tx) or tx.kind != TX_FUEL:
            continue
        tanker = vessels_by_pid.get(tx.tanker_pid)
        if tanker:
            removed = _reduce_vessel_fuel(tanker, tx.resource, tx.amount)
            messages.append(
                f"Fuel transaction: {tx.buyer} paid ◆{tx.total_cost:.0f} to {tx.seller} "
                f"for {removed:.1f}u {tx.resource} from '{tanker.get('name', '?')}'"
            )
        else:
            messages.append(
                f"Fuel transaction: tanker pid={tx.tanker_pid} not found — "
                "funds adjusted but fuel not reduced"
            )
    return messages


def _settle_transaction_funds(
    all_tx: list[Transaction],
    rebuilt: dict[str, Node],
) -> list[str]:
    """Debit each buyer and credit each seller in their rebuilt saves."""
    messages: list[str] = []
    if not all_tx:
        return messages

    funding: dict[str, Node] = {}
    for pid, save_root in rebuilt.items():
        game = save_root.get_child("GAME")
        if game:
            for s in game.get_children("SCENARIO"):
                if s.get("name") == "Funding":
                    funding[pid] = s
                    break

    for tx in all_tx:
        if not _tx_valid(tx):
            continue
        messages.extend(_adjust_funds(funding, tx.buyer, -tx.total_cost))
        messages.extend(_adjust_funds(funding, tx.seller, +tx.total_cost))

        # Fuel sales report themselves in _apply_tanker_fuel, where the tanker
        # is in hand. Everything else gets its line here.
        if tx.kind != TX_FUEL:
            detail = f" — {tx.note}" if tx.note else ""
            messages.append(
                f"{tx.kind.capitalize()} fee: {tx.buyer} paid ◆{tx.total_cost:.0f} "
                f"to {tx.seller}{detail}"
            )

    return messages


def _check_crew_integrity(rebuilt: dict[str, Node]) -> list[str]:
    """
    Warn about crew assignments that point at nobody.

    This has bitten the club already: a Kerbal dropped from the roster leaves
    the `crew` field on the part behind, KSP loads the save without a murmur,
    and the seat is simply empty forever. It is cheap to notice and very hard
    to spot by eye.
    """
    messages: list[str] = []
    for player_id, save_root in rebuilt.items():
        game = save_root.get_child("GAME")
        if game is None:
            continue
        roster_node = game.get_child("ROSTER")
        flightstate = game.get_child("FLIGHTSTATE")
        if roster_node is None or flightstate is None:
            continue
        roster  = {k.get("name", "") for k in roster_node.get_children("KERBAL")}
        missing = crew_aboard(flightstate.get_children("VESSEL")) - roster
        if missing:
            shown = ", ".join(sorted(missing)[:4])
            more  = f" (+{len(missing) - 4} more)" if len(missing) > 4 else ""
            messages.append(
                f"{player_id}: {len(missing)} crew assignment(s) name a Kerbal "
                f"missing from the roster: {shown}{more}. Those seats will load empty."
            )
    return messages


def _adjust_funds(funding: dict[str, Node], player_id: str, delta: float) -> list[str]:
    node = funding.get(player_id)
    if node is None:
        return []
    try:
        current = float(node.get("funds", "0"))
    except ValueError:
        return [f"Transaction: could not read {player_id}'s funds"]
    node.set("funds", repr(max(0.0, current + delta)))
    return []


def _tx_valid(tx: Transaction) -> bool:
    return bool(tx.buyer and tx.seller and tx.resource and tx.total_cost > 0)


def _reduce_vessel_fuel(vessel: Node, resource: str, amount: float) -> float:
    """
    Reduce `amount` units of `resource` across the vessel's PART > RESOURCE nodes.
    Returns the amount actually removed.
    """
    remaining = amount
    for part in vessel.get_children("PART"):
        if remaining <= 0:
            break
        for res in part.get_children("RESOURCE"):
            if res.get("name", "") != resource:
                continue
            try:
                cur  = float(res.get("amount", "0"))
                take = min(cur, remaining)
                res.set("amount", repr(max(0.0, cur - take)))
                remaining -= take
            except ValueError:
                pass
    return amount - remaining


def _previous_vessels(universal: Node | None) -> list[Node]:
    if universal is None:
        return []
    game = universal.get_child("GAME")
    if game is None:
        return []
    flightstate = game.get_child("FLIGHTSTATE")
    return flightstate.get_children("VESSEL") if flightstate else []


def _prune_ownership_lists(player_id: str, save_root: Node) -> list[str]:
    """
    Cut OWNED_VESSELS and OWNED_KERBALS down to what the player actually has.

    The plugin claims a vessel or a Kerbal the moment it sees one and never
    un-claims, so these lists accumulate: craft that were recovered, Kerbals
    that turned out to belong to somebody else, names from before ownership
    worked properly. Carrying that forward is wrong twice over. It is a
    standing leak, because the list is plain text naming rival crew. And it
    is the same stale-by-name reference that once let one player's entry
    claim another player's Kerbal.

    The rebuilt save is the authority: if it is not in your roster or your
    flight state, it is not yours.
    """
    game = save_root.get_child("GAME")
    if game is None:
        return []

    roster = game.get_child("ROSTER")
    mine_kerbals = {
        k.get("name", "") for k in (roster.get_children("KERBAL") if roster else [])
        if k.get("playerID", "") == player_id
    }
    flightstate = game.get_child("FLIGHTSTATE")
    mine_vessels = {
        v.get("persistentId", "")
        for v in (flightstate.get_children("VESSEL") if flightstate else [])
        if v.get("playerID", "") == player_id
    }

    messages: list[str] = []
    for scenario in game.get_children("SCENARIO"):
        if scenario.get("name") != "KSPClubScenario":
            continue

        block = scenario.get_child("OWNED_KERBALS")
        if block is not None:
            before = len(block.values)
            block.values = [kv for kv in block.values if kv[1] in mine_kerbals]
            dropped = before - len(block.values)
            if dropped:
                messages.append(
                    f"{player_id}: dropped {dropped} stale name(s) from "
                    f"OWNED_KERBALS."
                )

        block = scenario.get_child("OWNED_VESSELS")
        if block is not None:
            before = len(block.values)
            block.values = [kv for kv in block.values if kv[1] in mine_vessels]
            dropped = before - len(block.values)
            if dropped:
                messages.append(
                    f"{player_id}: dropped {dropped} stale id(s) from "
                    f"OWNED_VESSELS."
                )
    return messages


def _inject_launch_sites(save_root: Node, launch_sites: dict[str, str]) -> None:
    """
    Write the pad map into the save's KSPClubScenario as:

        LAUNCH_SITES
        {
            site = wade,KSC
            site = kent,Woomerang_Launch_Site
        }

    The plugin reads this on load, which is how every player's game learns who
    owns which pad without a second sync channel.
    """
    game = save_root.get_child("GAME")
    if game is None:
        return

    for scenario in game.get_children("SCENARIO"):
        if scenario.get("name") != "KSPClubScenario":
            continue

        # Replace any existing block so stale assignments cannot linger.
        scenario.children = [
            c for c in scenario.children if c.name != "LAUNCH_SITES"
        ]

        block = Node("LAUNCH_SITES")
        for player_id, site in sorted(launch_sites.items()):
            block.values.append(["site", f"{player_id},{site}"])
        scenario.children.append(block)
        return


def _build_universal(
    base_game: Node,
    canonical_ut: float,
    vessels: list[Node],
    kerbals: list[Node],
    dynamic_scenarios: list[Node],
    max_launch_id: int,
) -> Node:
    game = Node("GAME")
    game.values = [list(pair) for pair in base_game.values]
    game.set("Title", "KSP CLUB - Universal State")
    game.set("launchID", str(max_launch_id))

    _copy_child(base_game, game, "RemovedROCs")
    _copy_child(base_game, game, "CometNames")
    _copy_child(base_game, game, "PARAMETERS")

    for s in dynamic_scenarios:
        game.children.append(copy.deepcopy(s))

    base_fs = base_game.get_child("FLIGHTSTATE")
    game.children.append(_build_flightstate(base_fs, canonical_ut, vessels))

    _copy_child(base_game, game, "LoaderInfo")
    game.children.append(_build_roster(kerbals))
    _copy_child(base_game, game, "MESSAGESYSTEM")

    root = Node("ROOT")
    root.children.append(game)
    return root


def _build_player_save(
    contrib: PlayerContribution,
    player_game: Node,
    canonical_ut: float,
    all_vessels: list[Node],
    merged_kerbals: list[Node],
    dynamic_scenarios: list[Node],
    max_launch_id: int,
) -> Node:
    game = Node("GAME")
    game.values = [list(pair) for pair in contrib.game_values]
    game.set("launchID", str(max_launch_id))

    _copy_child(player_game, game, "RemovedROCs")
    _copy_child(player_game, game, "CometNames")

    if contrib.parameters is not None:
        game.children.append(copy.deepcopy(contrib.parameters))

    # Persistent scenarios (player's own career progression)
    for scenario in contrib.scenarios.values():
        game.children.append(copy.deepcopy(scenario))

    # Dynamic scenarios (shared world from universal)
    for s in dynamic_scenarios:
        game.children.append(copy.deepcopy(s))

    player_fs = player_game.get_child("FLIGHTSTATE")
    game.children.append(_build_flightstate(player_fs, canonical_ut, all_vessels))

    _copy_child(player_game, game, "LoaderInfo")
    game.children.append(_build_roster(merged_kerbals))
    _copy_child(player_game, game, "MESSAGESYSTEM")

    root = Node("ROOT")
    root.children.append(game)
    return root


def _build_flightstate(
    base_fs: Node | None,
    canonical_ut: float,
    vessels: list[Node],
) -> Node:
    fs = Node("FLIGHTSTATE")
    # Preserve cosmetic player preferences from their own flightstate
    version = base_fs.get("version", "1.12.5") if base_fs else "1.12.5"
    map_filter = base_fs.get("mapViewFiltering", "-1026") if base_fs else "-1026"
    commnet_track = base_fs.get("commNetUIModeTracking", "Network") if base_fs else "Network"
    commnet_flight = base_fs.get("commNetUIModeFlight", "Path") if base_fs else "Path"

    fs.values = [
        ["version", version],
        ["UT", repr(canonical_ut)],
        ["activeVessel", "0"],
        ["mapViewFiltering", map_filter],
        ["commNetUIModeTracking", commnet_track],
        ["commNetUIModeFlight", commnet_flight],
    ]
    fs.children = list(vessels)  # shallow ref — vessels are already deep-copied by advance step
    return fs


def _build_roster(kerbals: list[Node]) -> Node:
    roster = Node("ROSTER")
    roster.children = list(kerbals)
    return roster


def _copy_child(src: Node, dst: Node, name: str) -> None:
    child = src.get_child(name)
    if child is not None:
        dst.children.append(copy.deepcopy(child))


# How long debris survives before the merger sweeps it up. Three seasons at a
# merge a week. Clutter is not only clutter once sensors exist: a chaff cloud
# or a spent stage left in a useful orbit is cover, so this is deliberately
# generous and deliberately tunable (config/intel.json: debrisMaxAgeDays).
DEBRIS_MAX_AGE_DAYS = 21.0

KSP_DAY_SECONDS = 6 * 3600


def _purge_old_debris(
    vessels: list[Node],
    canonical_ut: float,
    max_age_seconds: float = DEBRIS_MAX_AGE_DAYS * KSP_DAY_SECONDS,
) -> tuple[list[Node], int]:
    """
    Remove Debris-type vessels older than max_age_seconds from the vessel list.
    Age is calculated as canonical_ut - lct (launch counter time = when it was created).
    A max_age_seconds of 0 or less keeps everything forever.
    Returns (filtered_vessels, count_removed).
    """
    if max_age_seconds <= 0:
        return list(vessels), 0
    kept = []
    removed = 0
    for vessel in vessels:
        if vessel.get("type", "") == "Debris":
            try:
                lct = float(vessel.get("lct", "0"))
                if (canonical_ut - lct) > max_age_seconds:
                    removed += 1
                    continue
            except ValueError:
                pass
        kept.append(vessel)
    return kept, removed


def _int_val(values: list[list[str]], key: str, default: int) -> int:
    for k, v in values:
        if k == key:
            try:
                return int(v)
            except ValueError:
                return default
    return default
