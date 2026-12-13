"""Harvest runner: read new messages from every harness into bronze Parquet.

Per harness: cursor is snapshotted, the reader is drained, rows are windowed and batch-flagged,
written, and only then is the cursor persisted. A reader exception restores the cursor and yields
an `error` row for that harness only.

Backfill window: rows whose own timestamp is older than backfill_days are dropped (their cursor
still advances, so they are never re-read).
Batch flag: a session whose first user message contains a line starting with `PKM_BATCH` has
batch=True on all its rows, across runs (known batch sessions are kept in cursor key `batch_sessions`).
"""
from __future__ import annotations

import json
import sys
import time
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Iterable

from agent_memory.bronze import Message, write_messages
from agent_memory.config import load_config
from agent_memory.cursor import Cursor
from agent_memory.readers import claude_code, codex, copilot, opencode, pi

MARKER = "PKM_BATCH"


@dataclass
class RunRow:
    ts: str
    stage: str
    harness: str
    status: str
    sessions: int
    messages: int
    error: str | None


def default_sources() -> dict[str, tuple[Callable, Path]]:
    h = Path.home()
    return {
        "claude": (claude_code.read_new, h / ".claude" / "projects"),
        "pi": (pi.read_new, h / ".pi" / "agent" / "sessions"),
        "copilot": (copilot.read_new, h / ".copilot" / "session-state"),
        "codex": (codex.read_new, h / ".codex" / "sessions"),
        "opencode": (opencode.read_new, h / ".local" / "share" / "opencode"),
    }


def _has_marker(text: str) -> bool:
    return any(line.strip().startswith(MARKER) for line in text.splitlines())


def _flag_batch(rows: list[Message], cursor: Cursor) -> list[Message]:
    known: set[str] = set(cursor.get("batch_sessions").get("ids", []))
    first: dict[tuple, Message] = {}
    for r in rows:
        k = (r.harness, r.session_id)
        if r.role.endswith("user") and (k not in first or r.seq < first[k].seq):
            first[k] = r
    starts = {(r.harness, r.session_id) for r in rows if r.seq == 0}
    for k, r in first.items():
        sk = f"{k[0]}:{k[1]}"
        if k in starts and sk not in known and _has_marker(r.text):
            known.add(sk)
    cursor.set("batch_sessions", {"ids": sorted(known)})
    return [replace(r, batch=True) if f"{r.harness}:{r.session_id}" in known else r for r in rows]


def harvest(root: Path, now: float | None = None, sources: dict | None = None) -> list[RunRow]:
    root = Path(root)
    cfg = load_config(root)
    now = time.time() if now is None else now
    cutoff = datetime.fromtimestamp(now - cfg.backfill_days * 86400, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")
    sources = default_sources() if sources is None else sources
    cursor = Cursor(root, autosave=False)
    out: list[RunRow] = []
    for harness, (reader, src) in sources.items():
        stamp = datetime.fromtimestamp(now, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if not Path(src).exists():
            out.append(RunRow(stamp, "harvest", harness, "skipped", 0, 0, None))
            continue
        snap = cursor.snapshot()
        try:
            rows = [r for r in reader(Path(src), cursor, now, cfg.quiet_hours) if r.ts >= cutoff or not r.ts]
            rows = _flag_batch(rows, cursor)
            write_messages(rows, root)
            cursor.save()
            out.append(RunRow(stamp, "harvest", harness, "ok", len({r.session_id for r in rows}), len(rows), None))
        except Exception as e:  # noqa: BLE001 - isolate one harness from the rest
            cursor.restore(snap)
            out.append(RunRow(stamp, "harvest", harness, "error", 0, 0, f"{type(e).__name__}: {e}"))
    runs = root / ".state" / "runs.jsonl"
    runs.parent.mkdir(parents=True, exist_ok=True)
    with open(runs, "a") as fh:
        for r in out:
            fh.write(json.dumps(asdict(r)) + "\n")
    return out


def main(argv: Iterable[str] | None = None) -> int:
    root = load_config().root
    t = time.time()
    rows = harvest(root)
    for r in rows:
        print(f"{r.harness:10} {r.status:8} sessions={r.sessions} messages={r.messages} {r.error or ''}")
    print(f"done in {time.time() - t:.1f}s", file=sys.stderr)
    return 1 if any(r.status == "error" for r in rows) else 0


if __name__ == "__main__":
    raise SystemExit(main())
