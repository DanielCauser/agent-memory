"""pkm CLI: read-back of the gold vault. Run as `python -m agent_memory.pkm`."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path

from agent_memory.config import load_config, resolve_root


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="pkm")
    ap.add_argument("--root", default=None, help="vault root (default: $PKM_ROOT or ~/.agent-memory)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("recall")
    r.add_argument("query")
    r.add_argument("--personal", action="store_true")
    c = sub.add_parser("context")
    c.add_argument("--cwd", default=".")
    c.add_argument("--hook", action="store_true", help="wrap as SessionStart hook JSON")
    args = ap.parse_args(argv)
    gold = load_config(resolve_root(args.root)).root / "gold"
    if args.cmd == "recall":
        from agent_memory.recall import recall
        out = recall(args.query, gold, personal=args.personal)
        if out:
            print(out)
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
