"""
Layer separation: split a parsed KSP save into persistent (player-owned)
and dynamic (shared world) pieces.

Persistent layer — belongs to a player, never overwritten by sync:
  - Their own VESSELs (identified by playerID field stamped by the plugin)
  - Their own KERBALs (same)
  - Career progression SCENARIOs (funds, science, tech tree, contracts, etc.)

Dynamic layer — synced from the universal state each week:
  - Other players' VESSELs
  - Other players' KERBALs
  - World-state SCENARIOs (facility levels, asteroids, comms network, etc.)

The FLIGHTSTATE.UT is special: the canonical UT comes from the universal state
(max UT across all submissions), not from any one player's save.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from merger.sfs.parser import Node

# --- SCENARIO classification ---

# These scenarios track a player's career progression and belong to them alone.
PERSISTENT_SCENARIOS: frozenset[str] = frozenset({
    "Funding",
    "Reputation",
    "ResearchAndDevelopment",
    "ProgressTracking",
    "ContractSystem",
    "VesselRecovery",
    "ScenarioAchievements",
    "PartUpgradeManager",
    "AlarmClockScenario",
    "KerbalInventoryScenario",
    "ScenarioNewGameIntro",
    "DeployedScience",        # player's own deployed science instruments
    "SCANcontroller",         # player's own map scan data
    "KSPClubScenario",               # plugin's owned-vessel-IDs list
    "ScenarioUpgradeableFacilities", # each player upgrades their own KSC buildings
    "StrategySystem",                # each player manages their own admin strategies
    "ScenarioCustomWaypoints",       # each player sets their own waypoints
    "ScenarioContractEvents",        # each player's own mission control event log
    "SentinelScenario",              # each player manages their own sentinel targets
    "ScenarioDestructibles",         # each player has their own building damage state
})

# These scenarios describe the shared world state and come from the universal state.
DYNAMIC_SCENARIOS: frozenset[str] = frozenset({
    "ROCScenario",               # world surface features
    "ResourceScenario",          # world resource seed / settings
    "ScenarioDiscoverableObjects", # shared asteroid / comet spawning
    "CommNetScenario",           # shared communications network
    "KPBSScenario",              # shared planetary base systems world state
})

# Base-game named Kerbals that ship with KSP. These are never player-owned;
# they live in the universal/dynamic layer.
STOCK_KERBALS: frozenset[str] = frozenset({
    "Jebediah Kerman",
    "Valentina Kerman",
    "Bill Kerman",
    "Bob Kerman",
    "Lodwin Kerman",
    "Genelan Kerman",
    "Aldoly Kerman",
    "Shepoly Kerman",
    "Mortimer Kerman",
    "Wernher von Kerman",
})


# Transaction kinds. All of them move funds between two agencies; only "fuel"
# also drains a tanker.
TX_FUEL   = "fuel"
TX_LAUNCH = "launch"   # launch-services fee for using another agency's pad


@dataclass
class Transaction:
    """A payment between two agencies, recorded by the plugin during gameplay."""
    buyer:      str
    seller:     str
    resource:   str
    amount:     float
    total_cost: float
    tanker_pid: str   # persistentId of the tanker vessel as a string
    timestamp:  float
    kind:       str = TX_FUEL
    note:       str = ""


# Historical name — transactions used to only ever be fuel sales.
FuelTransaction = Transaction


@dataclass
class PlayerContribution:
    """
    Everything extracted from one player's save submission that belongs to them.
    This is the unit that gets merged into the universal state.
    """
    player_id: str
    ut: float                               # UT from this save (used to find max)
    game_values: list[list[str]]            # top-level GAME key-value pairs
    parameters: Node | None                 # GAME > PARAMETERS block
    vessels: list[Node] = field(default_factory=list)
    kerbals: list[Node] = field(default_factory=list)
    scenarios: dict[str, Node] = field(default_factory=dict)  # name -> Node
    transactions: list[FuelTransaction] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def previous_owners(universal: Node | None) -> dict[str, str]:
    """
    persistentId → the player the last merge assigned it to.

    This is the ledger `extract` checks a submission against. Without it the
    merger trusts whatever the save says, and a save is a text file on
    somebody else's computer.
    """
    if universal is None:
        return {}
    game = universal.get_child("GAME")
    if game is None:
        return {}
    flightstate = game.get_child("FLIGHTSTATE")
    if flightstate is None:
        return {}
    out: dict[str, str] = {}
    for vessel in flightstate.get_children("VESSEL"):
        pid   = vessel.get("persistentId", "")
        owner = vessel.get("playerID", "")
        if pid and owner:
            out[pid] = owner
    return out


def extract(
    root: Node,
    player_id: str,
    claim_untagged: bool = True,
    prior_owners: dict[str, str] | None = None,
) -> PlayerContribution:
    """
    Extract a PlayerContribution from a parsed save file.

    Ownership is determined in priority order:
      1. KSPClubScenario.OWNED_VESSELS / OWNED_KERBALS (most reliable — written
         by the plugin's in-memory tracking, survives before playerID stamp works)
      2. playerID field stamped on the vessel/Kerbal node by the plugin
      3. No playerID → claim_untagged fallback (pre-plugin saves)

    `prior_owners` is the previous merge's assignment of persistentId to
    player. When supplied, it overrules everything in the submission: a
    vessel the ledger gave to somebody else is never accepted here, whatever
    the file claims. Vessels the ledger has never seen are new launches and
    go through the normal rules.

    This is what makes the fog honest. Contacts are written into a player's
    save and come back next week in their submission; the stamp is skipped,
    but a stamp is one line anybody could delete. The ledger cannot be
    deleted from here, because it does not live here.
    """
    game = root.get_child("GAME")
    if game is None:
        raise ValueError("No GAME block found in save file")

    contrib = PlayerContribution(
        player_id=player_id,
        ut=0.0,
        game_values=list(game.values),
        parameters=game.get_child("PARAMETERS"),
    )

    # --- UT ---
    fs = game.get_child("FLIGHTSTATE")
    if fs is None:
        raise ValueError("No FLIGHTSTATE block found in save file")
    try:
        contrib.ut = float(fs.get("UT", "0"))
    except ValueError:
        contrib.warnings.append("Could not parse UT value; defaulting to 0")

    # Read authoritative ownership lists from KSPClubScenario if present
    owned_vessel_ids, owned_kerbal_names = _read_club_scenario(game)

    # --- vessels ---
    for vessel in fs.get_children("VESSEL"):
        pid = vessel.get("persistentId", "")
        vid = vessel.get("playerID", "")

        # Skip PRELAUNCH — vessel hasn't left the pad, shouldn't be in the shared universe
        if vessel.get("sit", "") == "PRELAUNCH":
            continue

        # Skip intel ghosts. The merger wrote these into the player's save as
        # their view of somebody else's hardware; they come back in the next
        # submission looking like ordinary vessels, and claiming one would
        # hand the observer a free copy of what they were only watching.
        if vessel.get_child("KSPCLUB_INTEL") is not None:
            continue

        # The ledger has the final say. A ghost with its stamp deleted still
        # carries a persistentId the last merge handed to somebody else, and
        # that is the thing a text editor cannot talk its way out of.
        if prior_owners:
            ledger_owner = prior_owners.get(pid)
            if ledger_owner is not None and ledger_owner != player_id:
                contrib.warnings.append(
                    f"Orphan vessel '{vessel.get('name', '?')}' "
                    f"(persistentId {pid}) appeared in {player_id}'s save but "
                    f"belongs to {ledger_owner} — ignored."
                )
                continue

        # Vessel transfer: player has gifted this vessel to someone else.
        # Change ownership now so it lands in the target's save after this merge.
        transfer_target = vessel.get("transferTarget", "")
        if transfer_target and (pid in owned_vessel_ids or vid == player_id):
            vessel.set("playerID", transfer_target)
            vessel.remove("transferTarget")
            contrib.vessels.append(vessel)
            contrib.warnings.append(
                f"Vessel '{vessel.get('name', '?')}' transferred from "
                f"{player_id} → {transfer_target}."
            )
            continue

        if pid in owned_vessel_ids:
            contrib.vessels.append(vessel)
        elif vid == player_id:
            contrib.vessels.append(vessel)
        elif vid == "" and pid not in owned_vessel_ids:
            if claim_untagged:
                contrib.vessels.append(vessel)
                contrib.warnings.append(
                    f"Vessel '{vessel.get('name', '?')}' has no playerID — "
                    f"claimed for {player_id}. Install the plugin to fix this."
                )

    # --- Kerbals ---
    roster = game.get_child("ROSTER")
    if roster:
        for kerbal in roster.get_children("KERBAL"):
            name = kerbal.get("name", "")
            kid  = kerbal.get("playerID", "")

            if name in STOCK_KERBALS:
                continue  # always dynamic layer

            # An explicit playerID stamp always beats the by-name OWNED_KERBALS
            # list. OWNED_KERBALS keys on name, so a rename leaves a stale entry
            # behind; without this guard that entry claims whichever Kerbal
            # happens to hold the name now — including another player's.
            if kid and kid != player_id:
                continue

            if kid == player_id or name in owned_kerbal_names:
                contrib.kerbals.append(kerbal)
            elif kid == "":
                if claim_untagged:
                    contrib.kerbals.append(kerbal)
                    contrib.warnings.append(
                        f"Kerbal '{name}' has no playerID — "
                        f"claimed for {player_id}. Install the plugin to fix this."
                    )

    # --- scenarios ---
    for scenario in game.get_children("SCENARIO"):
        name = scenario.get("name", "")
        if name in PERSISTENT_SCENARIOS:
            contrib.scenarios[name] = scenario
        elif name not in DYNAMIC_SCENARIOS:
            contrib.scenarios[name] = scenario
            contrib.warnings.append(
                f"Unknown SCENARIO '{name}' — treating as persistent (keeping with player)."
            )

    # --- fuel transactions from KSPClubScenario ---
    for scenario in game.get_children("SCENARIO"):
        if scenario.get("name") != "KSPClubScenario":
            continue
        txs = scenario.get_child("TRANSACTIONS")
        if not txs:
            break
        for tx in txs.get_children("TX"):
            try:
                contrib.transactions.append(Transaction(
                    buyer=tx.get("buyer", ""),
                    seller=tx.get("seller", ""),
                    resource=tx.get("resource", ""),
                    amount=float(tx.get("amount", "0")),
                    total_cost=float(tx.get("totalCost", "0")),
                    tanker_pid=tx.get("tankerPid", ""),
                    timestamp=float(tx.get("timestamp", "0")),
                    kind=tx.get("kind", TX_FUEL) or TX_FUEL,
                    note=tx.get("note", ""),
                ))
            except ValueError:
                contrib.warnings.append("Could not parse a fuel transaction — skipping.")
        break

    return contrib


def _read_club_scenario(game: Node) -> tuple[set[str], set[str]]:
    """
    Read the KSPClubScenario block and return (owned_vessel_ids, owned_kerbal_names).
    Both are sets of strings. Returns empty sets if the scenario is absent.
    """
    for scenario in game.get_children("SCENARIO"):
        if scenario.get("name") != "KSPClubScenario":
            continue
        vessel_ids: set[str] = set()
        owned_v = scenario.get_child("OWNED_VESSELS")
        if owned_v:
            vessel_ids = set(owned_v.get_all("id"))
        kerbal_names: set[str] = set()
        owned_k = scenario.get_child("OWNED_KERBALS")
        if owned_k:
            kerbal_names = set(owned_k.get_all("name"))
        return vessel_ids, kerbal_names
    return set(), set()
