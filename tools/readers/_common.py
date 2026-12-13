"""Shared helpers for harness readers. Strictly read-only over source stores."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path


def iso(value) -> str:
    """Normalise epoch seconds/millis or an ISO string to ISO-8601 UTC (Z)."""
    if value is None or value == "":
        return ""
    if isinstance(value, (int, float)):
        if value > 1e11:
            value = value / 1000.0
        return datetime.fromtimestamp(value, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"
    return str(value)


def is_quiet(mtime: float, now: float, quiet_hours: int) -> bool:
    return (now - mtime) >= quiet_hours * 3600


def read_new_jsonl(path: Path, offset: int):
    """Return (objects, new_offset) for complete, parseable lines after offset.

    A trailing line that does not parse (half-written) is left for next time."""
    objs = []
    with open(path, "rb") as fh:
        fh.seek(offset)
        data = fh.read()
    pos = 0
    while pos < len(data):
        nl = data.find(b"\n", pos)
        end = len(data) if nl == -1 else nl
        line = data[pos:end]
        try:
            obj = json.loads(line) if line.strip() else None
        except (ValueError, UnicodeDecodeError):
            if nl == -1:
                break  # half-written tail: retry later
            obj = None  # corrupt complete line: skip permanently
        if obj is not None:
            objs.append(obj)
        pos = end + 1 if nl != -1 else end
        if nl == -1:
            pos = len(data)
    return objs, offset + pos


def blocks_text(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return ""


def dumps(v) -> str:
    return v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)
