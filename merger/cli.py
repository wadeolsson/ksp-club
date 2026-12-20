"""
KSP CLUB command-line tool.

Usage:
  ksp-club status     [--saves-repo PATH]
  ksp-club validate   [--saves-repo PATH]
  ksp-club merge      [--saves-repo PATH] [--no-git] [--dry-run]
  ksp-club distribute [--saves-repo PATH] [--no-git]
  ksp-club add-player --id ID --name NAME --agency AGENCY [--saves-repo PATH] [--no-git]
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date, datetime
from pathlib import Path

from merger.sfs.parser import Node, parse
from merger.sfs.serializer import serialize
from merger.merge.builder import build
from merger.merge.mods import load_modlist
from merger.merge.layers import extract
from merger.merge import layers as layers_mod
from merger.merge import launchsites
from merger.merge import records
from merger.intel import manoeuvre
import merger.config as cfg
import merger.storage.git as git

# ---------------------------------------------------------------------------
# ANSI colour helpers (disabled when stdout isn't a tty)
# ---------------------------------------------------------------------------

_USE_COLOR = sys.stdout.isatty()

_G = "\033[32m"   # green
_Y = "\033[33m"   # yellow
_R = "\033[31m"   # red
_C = "\033[36m"   # cyan
_B = "\033[1m"    # bold
_X = "\033[0m"    # reset


def _c(text: str, *codes: str) -> str:
    if not _USE_COLOR:
        return text
    return "".join(codes) + str(text) + _X


def _ok(text: str) -> str:   return _c(text, _G)
def _warn(text: str) -> str: return _c(text, _Y)
def _err(text: str) -> str:  return _c(text, _R)
def _hi(text: str) -> str:   return _c(text, _B)


def _fmt_span(seconds: float) -> str:
    """
    A duration in *game* time, unsigned.

    Kept apart from _fmt_age, which measures wall-clock time since a file was
    touched. A KSP day is six hours, so the two disagree by a factor of four
    and using the wrong one turns a week of game time into "1d".
    """
    seconds = abs(seconds)
    if seconds < 120:
        return f"{int(seconds)}s"
    if seconds < KSP_DAY:
        return f"{seconds / 3600:.1f}h"
    return f"{seconds / KSP_DAY:.1f}d"


def _fmt_age(seconds: float) -> str:
    """Wall-clock age of a file, in real-world units."""
    if seconds < 120:
        return f"{int(seconds)}s"
    if seconds < 7200:
        return f"{int(seconds / 60)}m"
    if seconds < 172800:
        return f"{int(seconds / 3600)}h"
    return f"{int(seconds / 86400)}d"


def _fmt_ut(ut: float) -> str:
    """Format UT (seconds) as  Yy Dd Hh Mm Ss (KSP calendar)."""
    total = int(ut)
    s = total % 60;      total //= 60
    m = total % 60;      total //= 60
    h = total % 6;       total //= 6    # KSP day = 6 hours
    d = total % 426;     total //= 426  # KSP year = 426 days
    y = total
    parts = []
    if y: parts.append(f"Y{y}")
    if d: parts.append(f"D{d}")
    parts.append(f"{h:02d}:{m:02d}:{s:02d}")
    return " ".join(parts)


# ---------------------------------------------------------------------------
# Argument parser
# ---------------------------------------------------------------------------

def _make_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ksp-club",
        description="KSP CLUB — Dual-State Merge System",
    )
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")
    sub.required = True

    # shared --saves-repo arg injected into each subcommand below
    def _add_repo(p: argparse.ArgumentParser) -> None:
        p.add_argument(
            "--saves-repo", metavar="PATH",
            help="path to local ksp-club-saves clone (overrides env/config)",
        )

    def _add_no_git(p: argparse.ArgumentParser) -> None:
        p.add_argument(
            "--no-git", action="store_true",
            help="skip git pull/push (work with local files only)",
        )

    # status
    p_status = sub.add_parser("status", help="show submission status for all players")
    _add_repo(p_status)

    # validate
    p_val = sub.add_parser("validate", help="parse and validate all submissions without merging")
    _add_repo(p_val)

    # merge
    p_merge = sub.add_parser("merge", help="run the full weekly merge pipeline")
    _add_repo(p_merge)
    _add_no_git(p_merge)
    p_merge.add_argument(
        "--dry-run", action="store_true",
        help="run the merge but do not write any files or push",
    )
    p_merge.add_argument(
        "--claim-untagged", action="store_true", default=True,
        help="treat vessels/Kerbals with no playerID as owned by submitter (default: on)",
    )

    # distribute
    p_dist = sub.add_parser(
        "distribute",
        help="push current output/ saves to remote (without re-merging)",
    )
    _add_repo(p_dist)
    _add_no_git(p_dist)

    # subspaces
    p_sub = sub.add_parser(
        "subspaces",
        help="show each player's universe time, or change how they sync",
    )
    _add_repo(p_sub)
    _add_no_git(p_sub)
    p_sub.add_argument(
        "--set", metavar="PLAYER",
        help="player whose sync mode to change",
    )
    p_sub.add_argument(
        "--sync", metavar="MODE",
        help="free (stay put), leading (jump to furthest ahead), or a player id",
    )
    p_sub.add_argument(
        "--max-advance", metavar="DAYS", type=float,
        help="cap how many KSP days this player can be pulled forward per merge "
             "(0 = no cap)",
    )

    # records
    p_rec = sub.add_parser(
        "records", help="the club hall of fame: who got there first",
    )
    _add_repo(p_rec)
    _add_no_git(p_rec)
    p_rec.add_argument(
        "--unclaimed", action="store_true",
        help="show the milestones still up for grabs",
    )

    # intel
    p_intel = sub.add_parser(
        "intel", help="what a player knows about everybody else",
    )
    _add_repo(p_intel)
    p_intel.add_argument("player", nargs="?", help="player id (default: all)")

    # leaks
    p_leak = sub.add_parser(
        "leaks",
        help="what each player's output gives away about everybody else",
    )
    _add_repo(p_leak)
    p_leak.add_argument(
        "--strict", action="store_true",
        help="exit 1 if anything leaks (for CI, once fog of war is in)",
    )
    p_leak.add_argument(
        "--detail", action="store_true",
        help="list every exposed name instead of counting them",
    )

    # rendezvous
    p_rv = sub.add_parser(
        "rendezvous",
        help="put two or more players in the same subspace so they can fly together",
    )
    _add_repo(p_rv)
    _add_no_git(p_rv)
    p_rv.add_argument("players", nargs="*", help="player ids to bring together")
    p_rv.add_argument(
        "--clear", action="store_true",
        help="send everyone back to their own subspace",
    )

    # sites
    p_sites = sub.add_parser(
        "sites", help="show or assign each agency's home launch facility",
    )
    _add_repo(p_sites)
    _add_no_git(p_sites)
    p_sites.add_argument("--set", metavar="PLAYER", help="player to assign a site to")
    p_sites.add_argument(
        "--site", metavar="SITE",
        help="launch site identifier, e.g. KSC, Woomerang_Launch_Site, "
             "Desert_Launch_Site (use --site none to unassign)",
    )

    # add-player
    p_add = sub.add_parser("add-player", help="register a new player")
    _add_repo(p_add)
    _add_no_git(p_add)
    p_add.add_argument("--id",     required=True, help="player ID (e.g. wade)")
    p_add.add_argument("--name",   required=True, help="display name (e.g. Wade)")
    p_add.add_argument("--agency", required=True, help="agency name (e.g. Olsson Aerospace)")

    return parser


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def cmd_status(args: argparse.Namespace) -> int:
    config = _load_config(args)
    players = config.load_players()

    print(_hi(f"KSP CLUB — {config.saves_repo}"))
    print(f"Players: {len(players)}\n")

    for player in players:
        pid = player["id"]
        label = f"{player['displayName']} ({pid})"
        path = config.submission_path(pid)

        if not path.exists():
            print(f"  {_err('✗')} {label}")
            continue

        try:
            with open(path, encoding="utf-8") as f:
                root = parse(f.read())
            game  = root.get_child("GAME")
            fs    = game.get_child("FLIGHTSTATE") if game else None
            ut    = float(fs.get("UT", "0")) if fs else 0.0
            mtime = path.stat().st_mtime
            age   = (datetime.now() - datetime.fromtimestamp(mtime)).total_seconds()
            print(
                f"  {_ok('✓')} {label:25s}  "
                f"UT {_fmt_ut(ut):20s}  "
                f"submitted {_fmt_age(age)} ago"
            )
        except Exception as exc:
            print(f"  {_warn('?')} {label:25s}  (error reading save: {exc})")

    # Output status
    print()
    has_output = any(config.output_path(p["id"]).exists() for p in players)
    if has_output:
        print("Output saves are ready in output/")
    else:
        print(_warn("No output saves yet — run 'ksp-club merge' to generate them."))

    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    config = _load_config(args)
    players = config.load_players()
    allowed_parts = load_modlist(str(config.modlist_file))

    print(_hi("Validating submissions...\n"))

    total_warnings = 0
    any_error = False

    for player in players:
        pid = player["id"]
        path = config.submission_path(pid)
        label = f"{player['displayName']} ({pid})"

        if not path.exists():
            print(f"  {_err('MISSING')} {label}")
            any_error = True
            continue

        try:
            with open(path, encoding="utf-8") as f:
                root = parse(f.read())
        except Exception as exc:
            print(f"  {_err('PARSE ERROR')} {label}: {exc}")
            any_error = True
            continue

        try:
            contrib = extract(root, pid, claim_untagged=True)
        except ValueError as exc:
            print(f"  {_err('INVALID')} {label}: {exc}")
            any_error = True
            continue

        from merger.merge.mods import validate_parts
        mod_warnings = validate_parts([contrib], allowed_parts)
        all_warnings = contrib.warnings + mod_warnings
        total_warnings += len(all_warnings)

        ut_str = _fmt_ut(contrib.ut)
        print(
            f"  {_ok('✓')} {label:25s}  "
            f"{len(contrib.vessels):2d} vessels  "
            f"{len(contrib.kerbals):2d} Kerbals  "
            f"UT {ut_str}"
        )
        for w in all_warnings:
            print(f"       {_warn('!')} {w}")

    print()
    if any_error:
        print(_err(f"Validation failed — fix errors above before merging."))
        return 1
    elif total_warnings:
        print(_warn(f"Validation passed with {total_warnings} warning(s)."))
    else:
        print(_ok("Validation passed — no issues found."))
    return 0


def cmd_merge(args: argparse.Namespace) -> int:
    config = _load_config(args)

    print(_hi("KSP CLUB — Weekly Merge"))
    print("=" * 40)

    # 1. Git pull
    if not args.no_git:
        print("Pulling latest submissions...", end=" ", flush=True)
        try:
            result = git.pull(config.saves_repo)
            print(_ok(result))
        except RuntimeError as exc:
            print(_err(f"FAILED\n{exc}"))
            return 1

    # 2. Load players + submissions
    players  = config.load_players()
    player_ids = [p["id"] for p in players]
    submissions: dict = {}
    missing: list[str] = []

    print()
    for player in players:
        pid  = player["id"]
        path = config.submission_path(pid)
        if path.exists():
            try:
                with open(path, encoding="utf-8") as f:
                    submissions[pid] = parse(f.read())
                print(f"  {_ok('✓')} {player['displayName']:15s}  {path.name}")
            except Exception as exc:
                print(f"  {_err('✗')} {player['displayName']:15s}  parse error: {exc}")
                return 1
        else:
            print(f"  {_warn('—')} {player['displayName']:15s}  no submission")
            missing.append(pid)

    if missing:
        print(_warn(f"\nMissing submissions: {', '.join(missing)}"))

    if not submissions:
        print(_err("\nNo submissions found. Nothing to merge."))
        return 1

    # 3. Load mod list and fog-of-war tunables
    allowed_parts = load_modlist(str(config.modlist_file))
    intel_cfg     = config.load_intel()
    fog_of_war    = bool(intel_cfg.get("fogOfWar", False))
    min_delta_v   = float(intel_cfg.get("minReportedDvMs",
                                        manoeuvre.MIN_REPORTED_DV))

    from merger.intel.catalogue import Catalogue
    catalogues = {
        p["id"]: Catalogue.load(config.catalogue_file(p["id"]), p["id"])
        for p in players
    }

    intel_state = config.load_intel_state()

    # The previous world state is the ownership ledger. It has to be read
    # before anything is extracted, because it is what decides whether a
    # vessel in a submission is really the submitter's.
    old_universal = _load_old_universal(config)

    # 4. Run merge
    intel_events: dict[str, list] = {}
    print(f"\nMerging {len(submissions)} submission(s)...")
    try:
        universal, rebuilt, warnings, subspaces = build(
            submissions,
            claim_untagged=getattr(args, "claim_untagged", True),
            allowed_parts=allowed_parts or None,
            sync_config={p["id"]: p for p in players},
            launch_sites=launchsites.home_sites(players),
            debris_max_age_days=intel_cfg.get("debrisMaxAgeDays"),
            prior_owners=layers_mod.previous_owners(old_universal),
            catalogues=catalogues,
            fog_of_war=fog_of_war,
            min_delta_v=min_delta_v,
            previous_universal=old_universal,
            events_out=intel_events,
        )
    except Exception as exc:
        print(_err(f"Merge failed: {exc}"))
        return 1

    _print_subspaces(subspaces, players)

    # Both the launch audit and the hall of fame read the submissions, so
    # extract once and share.
    contributions = {}
    for pid, root in submissions.items():
        try:
            contributions[pid] = extract(
                root, pid, getattr(args, "claim_untagged", True),
                prior_owners=layers_mod.previous_owners(old_universal),
            )
        except Exception:
            continue

    _print_launch_report(contributions, players, config)
    new_records = _update_records(contributions, players, config, args)

    if warnings:
        print(f"\n{_warn(f'Warnings ({len(warnings)}):')} ")
        for w in warnings:
            print(f"  {_warn('!')} {w}")

    # 5. Write output
    if args.dry_run:
        print(_warn("\nDry run — no files written."))
    else:
        print("\nWriting output...")

        # Universal state
        config.universal_dir.mkdir(parents=True, exist_ok=True)
        _write_save(config.universal_dir / "persistent.sfs", universal)
        print(f"  → universal/persistent.sfs")

        # Per-player saves
        for pid, save_root in rebuilt.items():
            out_path = config.output_path(pid)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            _write_save(out_path, save_root)
            print(f"  → output/{pid}/persistent.sfs")

        # News feed. One truthful feed is generated, then split: each player
        # gets only what they own, are told, or saw. news/latest.json keeps
        # just the public events, because the whole repo is readable and the
        # Discord webhook posts from it.
        from merger.merge.news import generate as gen_news, write as write_news
        from merger.merge import visibility

        # Fog of war changes what a save means, so it is announced once, in
        # the week it starts. Without this the first fogged save looks like
        # the merger lost everybody's ships.
        notices: list[str] = []
        if fog_of_war and not intel_state.get("fogAnnounced"):
            notices.append(FOG_NOTICE)
            intel_state["fogAnnounced"] = True
            config.save_intel_state(intel_state)

        news      = gen_news(old_universal, universal, players,
                             records=new_records, notices=notices)
        relations = visibility.Relations.from_contributions(contributions.values())

        # Holding a contact on a vessel entitles you to the news about it:
        # withholding what the player can already see in their own save would
        # only make the feed look broken.
        knowledge = {
            pid: {c.target_pid for c in cat_.visible_at(subspaces[pid].target_ut)}
            for pid, cat_ in catalogues.items()
        } if fog_of_war else None

        feeds     = visibility.split_news(news, contributions.keys(), relations,
                                          knowledge)

        # Intelligence is addressed to one observer by construction: what
        # your tracking station noticed is not news, it is your news.
        for pid, events in intel_events.items():
            feed = feeds.get(pid)
            if feed is None:
                continue
            for event in events:
                feed["events"].insert(0, {
                    "player": pid, "agency": "INTEL",
                    "text": _intel_line(event, catalogues.get(pid)),
                    "visibility": visibility.OBSERVABLE, "subject": pid,
                })
        public    = visibility.public_news(news)

        for pid, feed in feeds.items():
            feed_path = config.output_dir / pid / "news.json"
            write_news(feed, str(feed_path))
            print(f"  → output/{pid}/news.json  ({len(feed['events'])} event(s))")

        if fog_of_war:
            for pid, catalogue in catalogues.items():
                catalogue.write(config.catalogue_file(pid))
            total = sum(len(c.contacts) for c in catalogues.values())
            print(f"  → intel/*.json  ({total} contact(s) across "
                  f"{len(catalogues)} catalogue(s))")

        news_path = str(config.saves_repo / "news" / "latest.json")
        write_news(public, news_path)
        withheld = len(news["events"]) - len(public["events"])
        print(f"  → news/latest.json  ({len(public['events'])} public event(s)"
              f", {withheld} withheld)")

        # 6. Git push
        if not args.no_git:
            print("\nPushing to remote...", end=" ", flush=True)
            try:
                week = date.today().isoformat()
                result = git.commit_and_push(
                    config.saves_repo,
                    f"merge: week of {week} ({len(submissions)} players)",
                )
                print(_ok(result))
            except RuntimeError as exc:
                print(_err(f"FAILED\n{exc}"))
                return 1

    print()
    print(_ok(f"Merge complete!") + f"  {len(rebuilt)} player save(s) ready in output/")
    if missing:
        print(_warn(f"Note: {', '.join(missing)} did not submit this week."))
    return 0


def cmd_distribute(args: argparse.Namespace) -> int:
    config = _load_config(args)
    players = config.load_players()

    # Check output saves exist
    ready = [p for p in players if config.output_path(p["id"]).exists()]
    if not ready:
        print(_err("No output saves found. Run 'ksp-club merge' first."))
        return 1

    print(f"Output saves ready for {len(ready)} player(s):")
    for player in ready:
        print(f"  → output/{player['id']}/persistent.sfs")

    if not args.no_git:
        print("\nPushing to remote...", end=" ", flush=True)
        try:
            result = git.commit_and_push(
                config.saves_repo,
                f"distribute: {date.today().isoformat()}",
            )
            print(_ok(result))
        except RuntimeError as exc:
            print(_err(f"FAILED\n{exc}"))
            return 1

    print(_ok("Done!") + " Players can pull and download from output/")
    return 0


def cmd_add_player(args: argparse.Namespace) -> int:
    config = _load_config(args)
    players = config.load_players()

    # Check for duplicate
    if any(p["id"] == args.id for p in players):
        print(_err(f"Player '{args.id}' already exists."))
        return 1

    # Update registry
    players.append({
        "id":          args.id,
        "displayName": args.name,
        "agencyName":  args.agency,
    })
    config.save_players(players)
    print(f"Added {args.name} ({args.id}) / {args.agency} to players.json")

    # Create dirs
    for directory in (config.submissions_dir / args.id, config.output_dir / args.id):
        directory.mkdir(parents=True, exist_ok=True)
        gitkeep = directory / ".gitkeep"
        if not gitkeep.exists():
            gitkeep.touch()

    print(f"Created submissions/{args.id}/  output/{args.id}/")

    if not args.no_git:
        print("Committing...", end=" ", flush=True)
        try:
            result = git.commit_and_push(
                config.saves_repo,
                f"add player: {args.id} ({args.name})",
            )
            print(_ok(result))
        except RuntimeError as exc:
            print(_err(f"FAILED\n{exc}"))
            return 1

    print(_ok(f"\nPlayer '{args.id}' is ready!"))
    print(f"Share the saves repo URL so they can upload to submissions/{args.id}/")
    return 0


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _load_config(args: argparse.Namespace) -> cfg.Config:
    try:
        config = cfg.resolve(getattr(args, "saves_repo", None))
        config.validate()
        return config
    except FileNotFoundError as exc:
        print(_err(str(exc)))
        sys.exit(1)


def _write_save(path: Path, root) -> None:
    with open(path, "w", encoding="utf-8") as f:
        f.write(serialize(root))


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Subspaces
# ---------------------------------------------------------------------------

KSP_DAY  = 6 * 3600
KSP_YEAR = 426 * KSP_DAY


def _fmt_ut(ut: float) -> str:
    """Render a UT on the stock Kerbin calendar: 'Y1 D142'."""
    year = int(ut // KSP_YEAR) + 1
    day  = int((ut % KSP_YEAR) // KSP_DAY) + 1
    return f"Y{year} D{day}"


def _fmt_delta(seconds: float) -> str:
    if abs(seconds) < 1:
        return "—"
    days = seconds / KSP_DAY
    if abs(days) < 1:
        return f"+{seconds / 3600:.1f}h"
    return f"+{days:.1f}d"


def _print_subspaces(subspaces: dict, players: list[dict]) -> None:
    """Show where each player's universe sits after the merge."""
    if not subspaces:
        return

    names = {p["id"]: p.get("displayName", p["id"]) for p in players}
    leader = max(s.target_ut for s in subspaces.values())

    print("\nSubspaces:")
    for pid, s in sorted(subspaces.items(), key=lambda kv: -kv[1].target_ut):
        behind = leader - s.target_ut
        trail  = "" if behind < 1 else _warn(f"  {behind / KSP_DAY:.1f}d behind")
        moved  = _fmt_delta(s.advanced)
        print(
            f"  {names.get(pid, pid):12s} {_fmt_ut(s.target_ut):>10s}"
            f"  {moved:>7s}  {s.note}{trail}"
        )


def cmd_subspaces(args: argparse.Namespace) -> int:
    """Show each player's subspace, or change one player's sync mode."""
    config = _load_config(args)
    players = config.load_players()
    valid_ids = {p["id"] for p in players}

    # --- mutate mode ---
    if args.set:
        if args.set not in valid_ids:
            print(_err(f"Unknown player '{args.set}'. Known: {', '.join(sorted(valid_ids))}"))
            return 1
        if args.sync is None and args.max_advance is None:
            print(_err("Nothing to change. Pass --sync and/or --max-advance."))
            return 1

        if args.sync is not None:
            mode = args.sync.strip()
            if mode not in {"free", "leading"} and mode not in valid_ids:
                print(_err(
                    f"Invalid --sync '{mode}'. Use 'free', 'leading', or a player id "
                    f"({', '.join(sorted(valid_ids))})."
                ))
                return 1
            if mode == args.set:
                print(_err("A player cannot sync to themselves."))
                return 1

        for player in players:
            if player["id"] != args.set:
                continue
            if args.sync is not None:
                player["sync"] = args.sync.strip()
                print(f"{_ok('✓')} {args.set} sync mode → {player['sync']}")
            if args.max_advance is not None:
                if args.max_advance <= 0:
                    player.pop("maxAdvance", None)
                    print(f"{_ok('✓')} {args.set} catch-up cap removed")
                else:
                    player["maxAdvance"] = args.max_advance * KSP_DAY
                    print(f"{_ok('✓')} {args.set} catch-up cap → {args.max_advance:g}d per merge")

        config.save_players(players)
        print(_warn("\nTakes effect on the next merge."))
        return 0

    # --- read-only view ---
    print("Subspace settings")
    print("=" * 60)
    for player in players:
        pid  = player["id"]
        mode = player.get("sync", "free")
        cap  = player.get("maxAdvance", 0)
        cap_txt = f"  cap {float(cap) / KSP_DAY:.1f}d/merge" if cap else ""

        path = config.submission_path(pid)
        where = ""
        if path.exists():
            try:
                with open(path, encoding="utf-8") as f:
                    root = parse(f.read())
                fs = root.get_child("GAME").get_child("FLIGHTSTATE")
                where = f"  (submitted at {_fmt_ut(float(fs.get('UT')))})"
            except Exception:
                where = ""

        print(f"  {player.get('displayName', pid):12s} sync={mode:10s}{cap_txt}{where}")

    print()
    print("Change with:  ksp-club subspaces --set wade --sync ed")
    print("  free      stay on your own clock (default, fully async)")
    print("  leading   jump to whoever is furthest ahead")
    print("  <player>  match that player's clock, to rendezvous for a live session")
    return 0


# ---------------------------------------------------------------------------
# Launch facilities
# ---------------------------------------------------------------------------

def _previous_universal_ut(config) -> float:
    """UT of the last merge, so the launch audit only reports new launches."""
    path = config.universal_dir / "persistent.sfs"
    if not path.exists():
        return 0.0
    try:
        with open(path, encoding="utf-8") as f:
            root = parse(f.read())
        return float(root.get_child("GAME").get_child("FLIGHTSTATE").get("UT"))
    except Exception:
        return 0.0


def _print_launch_report(contributions: dict, players: list[dict], config) -> None:
    """Show where each agency launched from since the last merge."""
    since = _previous_universal_ut(config)
    audit = launchsites.audit(contributions, players, since_ut=since)
    if not audit.by_player and not audit.warnings:
        return

    names = {p["id"]: p.get("displayName", p["id"]) for p in players}

    if audit.by_player:
        print("\nLaunches since last merge:")
        for pid, counts in sorted(audit.by_player.items()):
            detail = ", ".join(
                f"{n}× {launchsites.site_label(site)}"
                for site, n in sorted(counts.items(), key=lambda kv: -kv[1])
            )
            print(f"  {names.get(pid, pid):12s} {detail}")

    for trespass in audit.trespasses:
        pid, owner, site, vessel = trespass
        print(_warn(
            f"  ! {names.get(pid, pid)} used {names.get(owner, owner)}'s "
            f"{launchsites.site_label(site)} for '{vessel}'"
        ))


def cmd_sites(args: argparse.Namespace) -> int:
    """Show or assign each agency's home launch facility."""
    config = _load_config(args)
    players = config.load_players()
    valid_ids = {p["id"] for p in players}

    if args.set:
        if args.set not in valid_ids:
            print(_err(f"Unknown player '{args.set}'. Known: {', '.join(sorted(valid_ids))}"))
            return 1
        if not args.site:
            print(_err("Pass --site. Use --site none to unassign."))
            return 1

        site = args.site.strip()
        homes = launchsites.home_sites(players)

        if site.lower() in {"none", "clear", ""}:
            for player in players:
                if player["id"] == args.set:
                    player.pop("launchSite", None)
            config.save_players(players)
            print(f"{_ok('✓')} {args.set} unassigned")
            return 0

        normalised = launchsites.normalise(site)
        holder = launchsites.owner_of_site(normalised, homes)
        if holder and holder != args.set:
            print(_err(
                f"{launchsites.site_label(normalised)} is already "
                f"{holder}'s home site. Unassign them first."
            ))
            return 1

        for player in players:
            if player["id"] == args.set:
                player["launchSite"] = normalised
        config.save_players(players)
        print(f"{_ok('✓')} {args.set} → {launchsites.site_label(normalised)}")
        return 0

    # --- read-only view ---
    print("Launch facilities")
    print("=" * 60)
    assigned = launchsites.home_sites(players)
    for player in players:
        pid = player["id"]
        site = assigned.get(pid)
        label = launchsites.site_label(site) if site else _warn("unassigned")
        print(f"  {player.get('displayName', pid):12s} {label}")

    print()
    print("Assign with:  ksp-club sites --set kent --site Woomerang_Launch_Site")
    print()
    print("Stock sites:  KSC                    equatorial — cheap to equatorial orbit")
    print("              Woomerang_Launch_Site  far north — cheap polar, costly equatorial")
    print("              Desert_Launch_Site     low latitude, Making History")
    print("              Island_Airfield        runway only")
    print()
    print("Latitude is the point: different pads make different orbits cheap, so")
    print("agencies specialise, and launch services become worth buying.")
    return 0


def cmd_rendezvous(args: argparse.Namespace) -> int:
    """
    Bring players into one subspace.

    A live session only works if everyone is on the same clock, and time only
    moves forward, so the group meets at whoever is furthest ahead. Everyone
    else is advanced to them on the next merge.
    """
    config = _load_config(args)
    players = config.load_players()
    valid_ids = {p["id"] for p in players}

    if args.clear:
        for player in players:
            player["sync"] = "free"
        config.save_players(players)
        print(f"{_ok('✓')} everyone back in their own subspace")
        print(_warn("Takes effect on the next merge."))
        return 0

    if len(args.players) < 2:
        print(_err("Name at least two players, e.g. ksp-club rendezvous wade kent"))
        return 1

    unknown = [p for p in args.players if p not in valid_ids]
    if unknown:
        print(_err(f"Unknown player(s): {', '.join(unknown)}"))
        return 1

    # Who is furthest ahead? That is where the group meets.
    uts: dict[str, float] = {}
    for pid in args.players:
        path = config.submission_path(pid)
        if not path.exists():
            print(_err(f"{pid} has no submission yet — cannot tell what clock they are on."))
            return 1
        try:
            with open(path, encoding="utf-8") as f:
                root = parse(f.read())
            uts[pid] = float(root.get_child("GAME").get_child("FLIGHTSTATE").get("UT"))
        except Exception as exc:
            print(_err(f"Could not read {pid}'s submission: {exc}"))
            return 1

    leader = max(uts, key=lambda pid: uts[pid])

    print(f"Meeting point: {leader} at {_fmt_ut(uts[leader])}")
    print()
    for player in players:
        pid = player["id"]
        if pid not in args.players:
            continue
        if pid == leader:
            player["sync"] = "free"
            print(f"  {pid:12s} stays put (furthest ahead)")
        else:
            player["sync"] = leader
            gap = uts[leader] - uts[pid]
            print(f"  {pid:12s} advances {gap / KSP_DAY:.1f}d to join them")

    config.save_players(players)

    print()
    print(_warn("Takes effect on the next merge. After that:"))
    print("  1. everyone pulls their new save")
    print("  2. one of you runs:  python3 live/relay.py --key <something>")
    print("  3. the others set liveHost to that machine's Tailscale address")
    print("  4. Space Centre → KSP CLUB → Live Session → Join")
    return 0


# ---------------------------------------------------------------------------
# Hall of fame
# ---------------------------------------------------------------------------

def _update_records(
    contributions: dict, players: list[dict], config, args
) -> list[str]:
    """
    Award any newly reached milestones and report them.

    Returns the announcement lines, so the news feed can carry them too.
    """
    hof = records.HallOfFame.load(config.records_file)
    before = set(hof.claims)

    announcements = records.update(hof, contributions, date.today().isoformat())

    if announcements:
        print("\n" + _ok("NEW RECORDS"))
        for line in announcements:
            print(f"  {_ok('*')} {line}")

    if not args.dry_run:
        hof.write(config.records_file)

    # Standings, but only once there is something to stand on.
    if hof.claims:
        names = {p["id"]: p.get("displayName", p["id"]) for p in players}
        print("\nStandings:")
        for pid, firsts, points in hof.standings([p["id"] for p in players]):
            flag = _ok(" <-- new") if any(
                hof.claims[k].player == pid and k not in before
                for k in hof.claims
            ) else ""
            print(f"  {names.get(pid, pid):12s} {firsts:3d} firsts  {points:5d} pts{flag}")

    return announcements


def cmd_records(args: argparse.Namespace) -> int:
    """Show the club hall of fame."""
    config = _load_config(args)
    players = config.load_players()
    names = {p["id"]: p.get("displayName", p["id"]) for p in players}

    hof = records.HallOfFame.load(config.records_file)

    if args.unclaimed:
        open_keys = [
            key for key, _, _ in records.MILESTONES if key not in hof.claims
        ]
        print("Still up for grabs")
        print("=" * 56)
        if not open_keys:
            print("  Nothing. Every milestone has been claimed.")
            return 0
        for key in open_keys:
            print(f"  {records.display_name(key):34s} {records.points(key):4d} pts")
        print()
        print(f"{len(open_keys)} milestone(s) unclaimed.")
        return 0

    if not hof.claims:
        print("No records yet. Run a merge to start the race.")
        return 0

    print("KSP CLUB — Hall of Fame")
    print("=" * 72)
    for key in sorted(hof.claims, key=records.sort_order):
        claim = hof.claims[key]
        holder = names.get(claim.player, claim.player)
        when = records.format_program_time(claim.program_ut)

        print(f"  {records.display_name(key):34s} {holder:12s} "
              f"{when:>8s}  {records.points(key):4d} pts")

        # Anyone who got there later, and how their programme compared.
        chasers = [
            (p, ut) for p, ut in hof.fastest(key) if p != claim.player
        ]
        if chasers:
            detail = ", ".join(
                f"{names.get(p, p)} {records.format_program_time(ut)}"
                for p, ut in chasers
            )
            print(f"  {'':34s} {_warn('also: ' + detail)}")

    print()
    print("Standings")
    print("-" * 72)
    for pid, firsts, points in hof.standings([p["id"] for p in players]):
        print(f"  {names.get(pid, pid):12s} {firsts:3d} firsts  {points:5d} pts")

    unclaimed = sum(1 for key, _, _ in records.MILESTONES if key not in hof.claims)
    print()
    print(f"{len(hof.claims)} claimed, {unclaimed} still up for grabs "
          f"(ksp-club records --unclaimed)")
    print()
    print("Records are awarded on arrival and never reassigned. The time shown")
    print("is how far into that agency's own programme the feat happened, so a")
    print("slower agency cannot take a plaque back by grinding.")
    return 0


def _intel_line(event, catalogue) -> str:
    """One intelligence event, as the observer should read it."""
    label = event.contact_id
    if catalogue is not None:
        contact = catalogue.contacts.get(event.contact_id)
        if contact is not None:
            label = contact.display_name()

    start, end = event.window
    span = _fmt_span(end - start)

    if event.kind == "burned":
        # Deliberately bare. Which elements moved and how big the burn was
        # are real intelligence products and they live in the catalogue,
        # where the player can go and read them. A news feed that recites
        # "changed SMA, ECC, LPE, MNA; at least 29.9 m/s" hands every
        # observer a free flight analysis they did not earn, and buries the
        # one thing that is actually news.
        return (f"TRACK LOST: {label} is not where it should be. "
                f"It manoeuvred some time in the last {span}.")
    if event.kind == "decaying":
        return f"{label}'s orbit is decaying; its periapsis is in the atmosphere."
    if event.kind == "docked":
        return f"{label} {event.detail}."
    if event.kind == "split":
        return f"{label}: {event.detail} — tracking the piece separately."
    return f"CONTACT LOST: {label} is gone. No further information."


FOG_NOTICE = (
    "INTELLIGENCE UPDATE: rival craft no longer appear in your save as "
    "themselves. What you see now is your own tracking data — a contact at "
    "the orbit you last observed it in, labelled 'Contact N' until you get a "
    "better look. Nobody's ships have gone anywhere; you have simply stopped "
    "being told where they are. Your own fleet is unchanged, and agencies "
    "you are both Friendly with still see each other in full. Upgrading the "
    "tracking station is the cheapest way to see further."
)


def _load_old_universal(config) -> "Node | None":
    """The previous world state, or None on the club's first merge."""
    path = config.universal_dir / "persistent.sfs"
    if not path.exists():
        return None
    try:
        with open(path, encoding="utf-8") as f:
            return parse(f.read())
    except Exception:
        return None


def cmd_intel(args: argparse.Namespace) -> int:
    """Print each player's contact catalogue, newest observation first."""
    from merger.intel.catalogue import Catalogue, TIER_NAMES

    config = _load_config(args)
    config.validate()
    players = config.load_players()
    names   = {p["id"]: p.get("agencyName", p["id"]) for p in players}

    wanted = [p for p in players if not args.player or p["id"] == args.player]
    if not wanted:
        print(_err(f"Unknown player '{args.player}'."))
        return 1

    now = _previous_universal_ut(config)

    for player in wanted:
        pid       = player["id"]
        catalogue = Catalogue.load(config.catalogue_file(pid), pid)
        print()
        print(_hi(f"{names.get(pid, pid)} — {len(catalogue.contacts)} contact(s)"))

        if not catalogue.contacts:
            print("  Nothing detected. Upgrade the tracking station, or launch "
                  "something that can look.")
            continue

        ordered = sorted(catalogue.contacts.values(),
                         key=lambda c: -c.observed_ut)
        for contact in ordered:
            owner = (names.get(contact.owner, contact.owner)
                     if contact.knows_owner() else "unknown")
            age   = _fmt_span(contact.age(now)) if now else "—"
            print(f"  {contact.display_name():22s} "
                  f"{TIER_NAMES[contact.tier]:11s} "
                  f"{contact.size_class:2s}  "
                  f"owner {owner:18s} seen {age} ago")

    print()
    print("A contact is not hidden, it is old. KSP flies the last known orbit")
    print("forward, so a target that coasted is exactly where you think it is")
    print("and one that burned is not.")
    print()
    return 0


def cmd_leaks(args: argparse.Namespace) -> int:
    """
    Read the distributed output back and report what it discloses.

    This reads files, not memory, so it tests the merge as players receive it.
    """
    from merger.merge import leaks as leaks_mod
    from merger.merge.visibility import Relations

    config = _load_config(args)
    config.validate()
    players = config.load_players()

    outputs: dict[str, Node] = {}
    feeds:   dict[str, dict] = {}
    for player in players:
        pid = player["id"]
        save_path = config.output_path(pid)
        if save_path.exists():
            with open(save_path, encoding="utf-8") as f:
                outputs[pid] = parse(f.read())
        feed_path = config.output_dir / pid / "news.json"
        if feed_path.exists():
            with open(feed_path, encoding="utf-8") as f:
                feeds[pid] = json.load(f)

    if not outputs:
        print(_warn("No output saves found. Run a merge first."))
        return 0

    # Relations come from the submissions, because that is where the players
    # declare them; the output saves only echo them back.
    contributions = []
    for player in players:
        pid = player["id"]
        sub_path = config.submission_path(pid)
        if not sub_path.exists():
            continue
        with open(sub_path, encoding="utf-8") as f:
            contributions.append(extract(parse(f.read()), pid, claim_untagged=False))
    relations = Relations.from_contributions(contributions)

    secrets = leaks_mod.secrets_of(contributions, players)
    report  = leaks_mod.audit(outputs, players, relations, feeds, secrets=secrets)
    names  = {p["id"]: p.get("agencyName", p["id"]) for p in players}

    print()
    print(_hi("Disclosure audit"))
    print()

    if report.clean:
        print(f"  {_ok('No leaks.')} Every name in every output is one its "
              "recipient is entitled to.")
    elif args.detail:
        for recipient, exposures in sorted(report.by_recipient().items()):
            print(f"  {_hi(names.get(recipient, recipient))} can see:")
            for e in exposures:
                print(f"    {e.kind:6s} {e.detail}  (owned by {names.get(e.subject, e.subject)})")
            print()
    else:
        counts = report.counts()
        width  = max(len(names.get(r, r)) for r, _, _ in counts)
        for (recipient, subject, kind), n in sorted(counts.items()):
            print(f"  {names.get(recipient, recipient):{width}s} ← "
                  f"{names.get(subject, subject):{width}s} "
                  f"{n:4d} {kind}{'s' if n != 1 else ''}")
        print()
        print(f"  {_warn(str(len(report.leaked)) + ' disclosure(s)')}, "
              f"{len(report.permitted)} permitted by friendship")

    print()
    print("Mutual friendship entitles both sides to the full truth. Everything")
    print("else counted here is what fog of war has yet to take away: this")
    print("number is the Phase 1 scoreboard, and it should fall to the")
    print("friendly-only remainder.")
    print()

    if args.strict and not report.clean:
        return 1
    return 0


def main() -> None:
    parser = _make_parser()
    args   = parser.parse_args()

    commands = {
        "status":     cmd_status,
        "validate":   cmd_validate,
        "merge":      cmd_merge,
        "distribute": cmd_distribute,
        "add-player": cmd_add_player,
        "subspaces":  cmd_subspaces,
        "sites":      cmd_sites,
        "rendezvous": cmd_rendezvous,
        "records":    cmd_records,
        "leaks":      cmd_leaks,
        "intel":      cmd_intel,
    }

    handler = commands.get(args.command)
    if handler is None:
        parser.print_help()
        sys.exit(1)

    sys.exit(handler(args) or 0)


if __name__ == "__main__":
    main()
