"""Append the `daily` summary row to .state/runs.jsonl, from the stage rows written since the run began.

Usage: python -m agent_memory.daily_summary --offset N [--failed STAGE] [--lock-held]
`offset` is the number of lines runs.jsonl had when the run started.
Status: error (a stage failed), skipped (lock held, or extract skipped with nothing else new), noop (no stage had input), else ok.
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from agent_memory.config import load_config
from agent_memory.harvest import RunRow


def summarize(root: Path, offset: int, failed: str | None = None, lock_held: bool = False) -> RunRow:
    runs = Path(root) / ".state" / "runs.jsonl"
    runs.parent.mkdir(parents=True, exist_ok=True)
    lines = runs.read_text().splitlines() if runs.exists() else []
    rows = [json.loads(ln) for ln in lines[offset:] if ln.strip()]
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def total(stage: str, field: str) -> int:
        return sum(r[field] for r in rows if r["stage"] == stage)

    harvested, extracted, candidates = total("harvest", "messages"), total("extract", "sessions"), total("merge", "sessions")
    error = None
    if lock_held:
        status, error = "skipped", "lock held"
    elif failed:
        status, error = "error", f"{failed} failed"
    elif any(r["status"] == "error" for r in rows):
        status = "error"
        error = "; ".join(f"{r['stage']}/{r['harness']}: {r['error']}" for r in rows if r["status"] == "error")
    elif any(r["stage"] == "extract" and r["status"] == "skipped" for r in rows):
        if harvested or candidates:
            status, error = "ok", "extract skipped (model server down); merge ran"
        else:
            status, error = "skipped", "extract skipped (model server down)"
    elif harvested == 0 and extracted == 0 and candidates == 0:
        status = "noop"
    else:
        status = "ok"
    row = RunRow(ts, "daily", "all", status, extracted, harvested, error)
    with open(runs, "a") as fh:
        fh.write(json.dumps(asdict(row)) + "\n")
    return row


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--offset", type=int, default=0)
    ap.add_argument("--failed")
    ap.add_argument("--lock-held", action="store_true")
    a = ap.parse_args(argv)
    row = summarize(load_config().root, a.offset, a.failed, a.lock_held)
    print(f"daily {row.status}: {row.error or ''}")
    return 1 if row.status == "error" or a.lock_held else 0


if __name__ == "__main__":
    sys.exit(main())
