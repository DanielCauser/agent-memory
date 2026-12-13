"""Shared gold-vault note loading, rendering and usage logging for recall/context."""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

from agent_memory.merge import _front

EXCLUDED_DIRS = {"_dashboards", "archive"}
EXCLUDED_STATUS = {"superseded", "archived", "done", "complete", "completed"}


@dataclass
class Note:
    rel: str
    title: str
    description: str
    body: str  # lines after the heading
    fm: dict

    def values(self, key: str) -> list[str]:
        v = self.fm.get(key)
        if v is None:
            return []
        return [str(x).strip().lower() for x in (v if isinstance(v, list) else [v])]


def recency(n: Note) -> int:
    """Ordinal of the note's `updated` (date or ISO timestamp); 0 when missing/unparseable."""
    try:
        return date.fromisoformat(str(n.fm.get("updated", ""))[:10]).toordinal()
    except ValueError:
        return 0


def _first_sentence(body: str) -> str:
    para = []
    for ln in body.splitlines():
        if not ln.strip():
            if para:
                break
            continue
        if ln.startswith(("#", "<!--")) and not para:
            continue
        para.append(ln.strip())
    text = " ".join(para)
    m = re.match(r"(.+?[.!?])(\s|$)", text)
    return m.group(1) if m else text


def load_notes(gold: Path, personal: bool = False) -> list[Note]:
    """Active, non-archived notes under gold/<folder>/*.md; personal ones only if asked."""
    notes = []
    for p in sorted(gold.rglob("*.md")) if gold.is_dir() else []:
        if EXCLUDED_DIRS & set(p.relative_to(gold).parts[:-1]) or len(p.relative_to(gold).parts) < 2:
            continue
        text = p.read_text()
        try:
            fm = _front(text)
        except ValueError:
            fm = {}
        if str(fm.get("status", "")).lower() in EXCLUDED_STATUS or (fm.get("scope") == "personal" and not personal):
            continue
        rest = re.sub(r"\A---\n.*?\n---\n?", "", text, count=1, flags=re.S)
        lines = rest.splitlines()
        title, idx = p.stem, None
        for i, ln in enumerate(lines):
            if ln.startswith("# "):
                title, idx = ln[2:].strip(), i
                break
        body = "\n".join(lines[idx + 1:] if idx is not None else lines).strip()
        notes.append(Note(str(p.relative_to(gold)), title, _first_sentence(body), body, fm))
    return notes


def _clip(line: str, room: int) -> str:
    """Cut a line to at most room chars at a word boundary, ending with an ellipsis."""
    if len(line) <= room:
        return line
    if room < 2:
        return ""
    cut = line[:room - 1]
    if " " in cut and line[room - 1] != " ":
        cut = cut[:cut.rindex(" ")]
    return cut.rstrip() + "\u2026"


def render(notes: list[Note], max_chars: int) -> str:
    """`title - description (path)` per note plus first body lines, greedy in rank order, within max_chars."""
    blocks, used = [], 0
    for n in notes:
        head = f"{n.title} - {n.description} ({n.rel})" if n.description else f"{n.title} ({n.rel})"
        sep = 2 if blocks else 0
        if used + sep + len(head) > max_chars:
            continue
        lines, total = [head], used + sep + len(head)
        for ln in n.body.splitlines():
            if not ln.strip() or ln.startswith("<!--"):
                continue
            room = max_chars - total - 1
            if len(ln) > room:
                clipped = _clip(ln, room)
                if clipped:
                    lines.append(clipped)
                    total += len(clipped) + 1
                break
            lines.append(ln)
            total += len(ln) + 1
        blocks.append("\n".join(lines))
        used = total
    return "\n\n".join(blocks)


def log_usage(root: Path, **fields) -> None:
    state = root / ".state"
    state.mkdir(parents=True, exist_ok=True)
    rec = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "harness": os.environ.get("PKM_HARNESS", "unknown"), **fields}
    with (state / "usage.jsonl").open("a") as f:
        f.write(json.dumps(rec) + "\n")
