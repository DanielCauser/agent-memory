"""pkm CLI: read-back of the gold vault. Run as `python -m agent_memory.pkm`."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from agent_memory.config import load_config, resolve_root
from agent_memory.presets import preset_names


def _page(value: str) -> int:
    n = int(value)
    if n < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return n


def build_parser() -> argparse.ArgumentParser:
    """The pkm argument parser. Public so tests and docs checks can list the subcommands."""
    ap = argparse.ArgumentParser(prog="pkm")
    ap.add_argument("--root", default=None, help="vault root (default: $PKM_ROOT or ~/.agent-memory)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("recall")
    r.add_argument("query")
    r.add_argument("--personal", action="store_true")
    r.add_argument("--page", type=_page, default=1, metavar="N", help="page of results, from 1 (default: 1)")
    sh = sub.add_parser("show", help="print one note in full (path as printed by recall)")
    sh.add_argument("path")
    sh.add_argument("--personal", action="store_true")
    c = sub.add_parser("context")
    c.add_argument("--cwd", default=".")
    c.add_argument("--hook", action="store_true", help="wrap as SessionStart hook JSON")
    g = sub.add_parser("guard", help="check the vault is safe (not in the repo, no public remote)")
    g.add_argument("--pre-push", nargs=2, metavar=("REMOTE", "URL"), help="git pre-push mode")
    i = sub.add_parser("init", help="create the vault")
    i.add_argument("--harness", default="claude", choices=preset_names(),
                   help="preset for the extract and merge commands (default: claude)")
    sub.add_parser("run", help="run the daily pipeline")
    sc = sub.add_parser("schedule", help="run the daily pipeline on a schedule")
    ssub = sc.add_subparsers(dest="action", required=True)
    si = ssub.add_parser("install", help="install the daily job")
    si.add_argument("--at", default="07:30", metavar="HH:MM", help="time of day (default: 07:30)")
    ssub.add_parser("remove", help="remove the daily job")
    ssub.add_parser("status", help="show the daily job")
    mg = sub.add_parser("migrate", help="convert a legacy vault to OKF v0.3 in place")
    mg.add_argument("--dry-run", action="store_true", help="list the notes to convert; change nothing")
    vf = sub.add_parser("verify", help="record a human review of a note")
    vf.add_argument("slug")
    vf.add_argument("--as", dest="who", default=None, metavar="ID", help="reviewer id (default: git user.name)")
    d = sub.add_parser("doctor", help="check the setup")
    d.add_argument("--json", action="store_true", help="print the checks as JSON")
    sub.add_parser("instructions", help="print the instruction text for your agent")
    h = sub.add_parser("hook", help="print how to wire read-back into a harness")
    h.add_argument("harness", choices=preset_names())
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd in ("doctor", "instructions", "hook"):
        from agent_memory import doctor
        if args.cmd == "doctor":
            return doctor._cmd_doctor(args.root, args.json)
        return doctor._cmd_instructions() if args.cmd == "instructions" else doctor._cmd_hook(args.harness)
    if args.cmd in ("migrate", "verify"):
        from agent_memory import migrate
        root = resolve_root(args.root)
        try:
            if args.cmd == "verify":
                p = migrate.verify_note(root, args.slug, args.who)
                print(f"Verified {p.relative_to(root)}")
                return 0
            report = migrate.migrate_vault(root, dry_run=args.dry_run)
        except migrate.MigrateError as e:
            print(e, file=sys.stderr)
            return 1
        print(migrate.format_report(report, args.dry_run))
        if not args.dry_run:
            from agent_memory.guard import check_vault
            try:
                allowed = load_config(root).allowed_remotes
            except Exception:  # noqa: BLE001
                allowed = []
            left = check_vault(root, allowed)
            if left:
                print("Still to fix:")
                print("\n".join(f"- {p}" for p in left))
        return 0
    if args.cmd == "schedule":
        from agent_memory import schedule
        try:
            if args.action == "install":
                print(schedule.install(resolve_root(args.root), args.at))
            elif args.action == "remove":
                print(schedule.remove())
            else:
                print(schedule.status())
        except schedule.ScheduleError as e:
            print(e, file=sys.stderr)
            return 1
        return 0
    if args.cmd == "init":
        from agent_memory.init import InitError, init_vault
        root = resolve_root(args.root)
        try:
            warnings = init_vault(root, args.harness)
        except InitError as e:
            print(e, file=sys.stderr)
            return 1
        for w in warnings:
            print(f"warning: {w}", file=sys.stderr)
        print(f"Vault ready at {root}")
        return 0
    if args.cmd == "run":
        from agent_memory.runner import run_pipeline
        return run_pipeline(resolve_root(args.root))
    if args.cmd == "guard":
        from agent_memory.guard import check_push_url, check_vault
        cfg = load_config(resolve_root(args.root))
        problems = check_vault(cfg.root, cfg.allowed_remotes)
        if args.pre_push:
            problems += [p for p in check_push_url(args.pre_push[1], cfg.allowed_remotes)
                         if p not in problems]
        for p in problems:
            print(p, file=sys.stderr)
        return 1 if problems else 0
    gold = resolve_root(args.root) / "gold"
    if args.cmd == "recall":
        from agent_memory.recall import recall
        out = recall(args.query, gold, personal=args.personal, page=args.page, root_flag=args.root)
        if out:
            print(out)
    elif args.cmd == "show":
        from agent_memory.show import NoteNotFound, read_note
        try:
            text = read_note(gold, args.path, personal=args.personal)
        except NoteNotFound:
            print(f"no such note: {args.path}", file=sys.stderr)
            return 1
        sys.stdout.write(text)
        from agent_memory.notes import log_usage
        log_usage(gold.parent, cmd="show", cwd=os.getcwd(), path=args.path)
    elif args.cmd == "context":
        if os.environ.get("PKM_BATCH") == "1":
            return 0
        from agent_memory.context import context
        out = context(Path(args.cwd), gold)
        if out and args.hook:
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": out}}))
        elif out:
            print(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
