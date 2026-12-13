"""opencode reader over ~/.local/share/opencode/opencode.db (SQLite + WAL, read-only).

Tables: session(id, project_id, parent_id, directory, time_created, time_updated ms, ...),
message(id, session_id, time_created, data JSON {role:"user"|"assistant", ...}),
part(id, message_id, session_id, time_created, data JSON). Part data `type`:
  text       {text}                                   -> role of the owning message
  tool       {tool, callID, state:{status,input,output}}   -> "tool_use" (+ "tool_result" if completed)
  reasoning, step-start, step-finish, patch, file, compaction  -> skipped
Sessions with parent_id are
subagent sessions -> "sidechain:" role prefix. The live DB is never opened: even `?mode=ro`
touches the -shm file (verified by mtime), so db, -wal and -shm are copied to a temp dir and
the copy is opened `?mode=ro`. The temp copy is removed afterwards.
Quiet check uses session.time_updated. Cursor state per session: {updated, seq} where seq counts
rows already emitted (rows are generated in (part.time_created, part.id) order).
"""
from __future__ import annotations

import json
import shutil
import sqlite3
import tempfile
from pathlib import Path
from typing import Iterator

from agent_memory.bronze import Message
from agent_memory.cursor import Cursor
from agent_memory.readers._common import dumps, is_quiet, iso

HARNESS = "opencode"


def _snapshot(db: Path, tmp: Path) -> Path:
    """Copy db (+ -wal/-shm) to a scratch dir. Opening a WAL database, even `mode=ro`, updates the
    -shm index in place, so we never open the live files; we read a private copy instead."""
    for suffix in ("", "-wal", "-shm"):
        src = Path(str(db) + suffix)
        if src.exists():
            shutil.copy2(src, tmp / (db.name + suffix))
    return tmp / db.name


def _connect(db: Path) -> sqlite3.Connection:
    return sqlite3.connect(f"file:{db}?mode=ro", uri=True)


def read_new(source_root: Path, cursor: Cursor, now: float, quiet_hours: int) -> Iterator[Message]:
    db = Path(source_root) / "opencode.db"
    if not db.exists():
        return
    tmpdir = tempfile.TemporaryDirectory(prefix="pkm-opencode-")
    con = _connect(_snapshot(db, Path(tmpdir.name)))
    try:
        sessions = con.execute(
            "select id, parent_id, directory, time_created, time_updated from session order by time_created"
        ).fetchall()
        for sid, parent, directory, created, updated in sessions:
            if not is_quiet(updated / 1000.0, now, quiet_hours):
                continue
            key = f"{HARNESS}:{sid}"
            state = cursor.get(key)
            if state.get("updated", 0) >= updated:
                continue
            done = state.get("seq", 0)
            started_at = iso(created)
            prefix = "sidechain:" if parent else ""
            parts = con.execute(
                "select p.time_created, p.data, m.data from part p join message m on m.id = p.message_id "
                "where p.session_id = ? order by p.time_created, p.id", (sid,)
            ).fetchall()
            seq = 0
            for tc, pdata, mdata in parts:
                p, m = json.loads(pdata), json.loads(mdata)
                ts = iso(tc)
                rows = []
                if p.get("type") == "text" and str(p.get("text", "")).strip():
                    rows.append(("text", m.get("role", "assistant"), p["text"], None, None, None))
                elif p.get("type") == "tool":
                    stt = p.get("state") or {}
                    rows.append(("tool", "tool_use", "", p.get("tool"), dumps(stt.get("input")), None))
                    if stt.get("status") == "completed":
                        rows.append(("tool", "tool_result", "", p.get("tool"), None, dumps(stt.get("output", ""))))
                for _, role, text, tname, tin, tout in rows:
                    if seq >= done:
                        yield Message(HARNESS, sid, directory, started_at, ts, seq, prefix + role, text,
                                      tname, tin, tout, source_path=str(db))
                    seq += 1
            cursor.set(key, {"updated": updated, "seq": seq})
    finally:
        con.close()
        tmpdir.cleanup()
