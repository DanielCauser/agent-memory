"""Bronze schema and Parquet writer."""
from __future__ import annotations

import time
from collections import defaultdict
from dataclasses import dataclass, fields, asdict
from pathlib import Path

import duckdb

TOOL_OUTPUT_MAX = 2000


@dataclass
class Message:
    harness: str
    session_id: str
    project_dir: str
    started_at: str  # ISO-8601 UTC of the session start
    ts: str  # ISO-8601 UTC of this message
    seq: int
    role: str
    text: str
    tool_name: str | None = None
    tool_input: str | None = None
    tool_output: str | None = None
    source_path: str = ""
    batch: bool = False  # session launched by a model-launching script (PKM_BATCH)


_COLS = [f.name for f in fields(Message)]
_SCHEMA = (
    "harness VARCHAR, session_id VARCHAR, project_dir VARCHAR, started_at VARCHAR, "
    "ts VARCHAR, seq BIGINT, role VARCHAR, text VARCHAR, tool_name VARCHAR, "
    "tool_input VARCHAR, tool_output VARCHAR, source_path VARCHAR, batch BOOLEAN"
)


def write_messages(rows: list[Message], root: Path) -> Path | None:
    """Append rows as zstd Parquet under bronze/harness=<h>/month=<yyyy-mm>/<batch-ts>.parquet.

    Returns the bronze dir (or None if nothing to write)."""
    root = Path(root)
    bronze = root / "bronze"
    if not rows:
        return None
    groups: dict[tuple[str, str], list[Message]] = defaultdict(list)
    for r in rows:
        groups[(r.harness, (r.ts or r.started_at)[:7] or "unknown")].append(r)
    stamp = f"{time.time_ns()}"
    con = duckdb.connect()
    for (harness, month), msgs in groups.items():
        d = bronze / f"harness={harness}" / f"month={month}"
        d.mkdir(parents=True, exist_ok=True)
        con.execute(f"CREATE OR REPLACE TABLE t ({_SCHEMA})")
        data = []
        for m in msgs:
            row = asdict(m)
            if row["tool_output"] is not None:
                row["tool_output"] = row["tool_output"][:TOOL_OUTPUT_MAX]
            data.append([row[c] for c in _COLS])
        con.executemany(f"INSERT INTO t VALUES ({','.join('?' * len(_COLS))})", data)
        out = d / f"{stamp}.parquet"
        con.execute(f"COPY t TO '{out}' (FORMAT PARQUET, COMPRESSION ZSTD)")
    con.close()
    return bronze
