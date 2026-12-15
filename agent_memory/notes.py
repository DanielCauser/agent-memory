"""Shared gold-vault note loading, rendering and usage logging for recall/context."""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path

import yaml

from agent_memory.okf import FOLDER_TYPE, RESERVED, parse_front

EXCLUDED_DIRS = {"_dashboards", "archive"}
EXCLUDED_STATUS = {"deprecated", "superseded", "archived", "done", "complete", "completed"}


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

    def tags(self) -> list[str]:
        """OKF `tags` plus legacy `applies_to`, deduplicated."""
        return list(dict.fromkeys(self.values("tags") + self.values("applies_to")))

    def category(self) -> str:
        """Extension key `category`, else derived from the folder (corrections -> correction)."""
        cat = str(self.fm.get("category", "")).lower()
        if cat:
            return cat
        folder = self.rel.split("/")[0]
        return folder.rstrip("s") if folder in FOLDER_TYPE and folder != "info" else folder


def _ordinal(v) -> int:
    if isinstance(v, datetime):
        return v.date().toordinal()
    if isinstance(v, date):
        return v.toordinal()
    try:
        return date.fromisoformat(str(v or "")[:10]).toordinal()
    except ValueError:
        return 0


def recency(n: Note) -> int:
    """Ordinal of `generated.at`, falling back to legacy `updated`; 0 when missing/unparseable."""
    gen = n.fm.get("generated")
    return (_ordinal(gen.get("at")) if isinstance(gen, dict) else 0) or _ordinal(n.fm.get("updated"))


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


def is_visible(parts: tuple[str, ...], fm: dict, personal: bool) -> bool:
    """The one rule for which notes recall and show may return. `parts` is the path below gold."""
    if len(parts) < 2 or EXCLUDED_DIRS & set(parts[:-1]) or parts[-1] in RESERVED:
        return False
    if str(fm.get("status", "")).lower() in EXCLUDED_STATUS:
        return False
    return not (fm.get("scope") == "personal" and not personal)


def load_notes(gold: Path, personal: bool = False) -> list[Note]:
    """Active, non-archived notes under gold/<folder>/*.md; personal ones only if asked."""
    notes = []
    for p in sorted(gold.rglob("*.md")) if gold.is_dir() else []:
        parts = p.relative_to(gold).parts
        if len(parts) < 2 or EXCLUDED_DIRS & set(parts[:-1]) or p.name in RESERVED:
            continue
        text = p.read_text()
        try:
            fm = parse_front(text)
        except (ValueError, yaml.YAMLError):
            fm = {}
        if not is_visible(parts, fm, personal):
            continue
        rest = re.sub(r"\A---\n.*?\n---\n?", "", text, count=1, flags=re.S)
        lines = rest.splitlines()
        title, idx = p.stem, None
        for i, ln in enumerate(lines):
            if ln.startswith("# "):
                title, idx = ln[2:].strip(), i
                break
        body = "\n".join(lines[idx + 1:] if idx is not None else lines).strip()
        title = str(fm.get("title") or title)
        desc = " ".join(str(fm.get("description") or "").split()) or _first_sentence(body)
        notes.append(Note(str(p.relative_to(gold)), title, desc, body, fm))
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
    """`title - description (path)` per note, then first body lines, within max_chars.

    Headings first: every heading that fits is placed before any body line, so one long
    body cannot push later notes out. Leftover budget goes to bodies in rank order.
    """
    picked, used = [], 0
    for n in notes:
        head = f"{n.title} - {n.description} ({n.rel})" if n.description else f"{n.title} ({n.rel})"
        cost = len(head) + (2 if picked else 0)
        if used + cost <= max_chars:
            picked.append((n, [head]))
            used += cost
    for n, lines in picked:
        for ln in n.body.splitlines():
            if not ln.strip() or ln.startswith("<!--"):
                continue
            room = max_chars - used - 1
            if len(ln) > room:
                clipped = _clip(ln, room)
                if clipped:
                    lines.append(clipped)
                    used += len(clipped) + 1
                break
            lines.append(ln)
            used += len(ln) + 1
        if used >= max_chars - 1:
            break
    return "\n\n".join("\n".join(lines) for _, lines in picked)


def log_usage(root: Path, **fields) -> None:
    """Best-effort usage log. A read-only or sandboxed vault must not break recall."""
    if not (root / "config.toml").is_file():
        return  # not a vault yet: never create files before `pkm init`
    rec = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
           "harness": os.environ.get("PKM_HARNESS", "unknown"), **fields}
    try:
        state = root / ".state"
        state.mkdir(parents=True, exist_ok=True)
        with (state / "usage.jsonl").open("a") as f:
            f.write(json.dumps(rec) + "\n")
    except OSError:
        pass
