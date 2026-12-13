"""OKF v0.3 helpers: front matter, links, index/log files and a conformance check.

Spec: https://github.com/open-knowledge-format/open-knowledge-format/blob/527e81aff55992be21507e97004286789126f88c/SPEC.md
"""
from __future__ import annotations

import re
from datetime import date, datetime, timezone
from pathlib import Path

import yaml

FOLDER_TYPE = {"corrections": "Correction", "preferences": "Preference", "info": "Info", "projects": "Project"}
OKF_VERSION = "0.3"
RESERVED = {"index.md", "log.md"}
EXCLUDED_DIRS = {"_dashboards", "archive"}
INACTIVE_STATUS = {"deprecated", "superseded"}
_FRONT_RX = re.compile(r"---\n(.*?)\n---\n?", re.S)
_WIKILINK_RX = re.compile(r"\[\[([^\]|]+)(?:\|[^\]]*)?\]\]")
_DAY_RX = re.compile(r"^## (\d{4}-\d{2}-\d{2})\s*$")


def parse_front(text: str) -> dict:
    """YAML front matter as a dict. Raises ValueError if missing or not a mapping."""
    m = _FRONT_RX.match(text)
    if not m:
        raise ValueError("no front matter")
    data = yaml.safe_load(m.group(1))
    if not isinstance(data, dict):
        raise ValueError("front matter is not a mapping")
    return data


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_front(p: Path) -> dict:
    try:
        return parse_front(p.read_text())
    except (OSError, ValueError, yaml.YAMLError):
        return {}


def _title(p: Path, fm: dict) -> str:
    if fm.get("title"):
        return str(fm["title"])
    try:
        for ln in p.read_text().splitlines():
            if ln.startswith("# "):
                return ln[2:].strip()
    except (OSError, UnicodeDecodeError):
        pass
    return p.stem


def wikilinks_to_md(text: str, gold: Path) -> str:
    """Turn `[[slug]]` / `[[slug|label]]` into bundle-absolute Markdown links; unknown slug -> plain `slug`."""
    def repl(m: re.Match) -> str:
        slug = m.group(1).strip()
        for folder in FOLDER_TYPE:
            p = gold / folder / f"{slug}.md"
            if p.is_file():
                return f"[{_title(p, _read_front(p))}](/{folder}/{slug}.md)"
        return slug
    return _WIKILINK_RX.sub(repl, text)


def _is_datetime_with_offset(v) -> bool:
    if isinstance(v, datetime):
        return v.tzinfo is not None
    if isinstance(v, date) or not isinstance(v, str) or "T" not in v:
        return False
    try:
        return datetime.fromisoformat(v).tzinfo is not None
    except ValueError:
        return False


def _check_concept(rel: str, parts: tuple[str, ...], text: str) -> list[str]:
    try:
        fm = parse_front(text)
    except (ValueError, yaml.YAMLError) as e:
        return [f"{rel}: invalid front matter ({str(e).splitlines()[0]})"]
    errs = []
    typ = fm.get("type")
    if not isinstance(typ, str) or not typ.strip():
        errs.append(f"{rel}: missing type")
    elif len(parts) > 1 and parts[0] in FOLDER_TYPE and typ != FOLDER_TYPE[parts[0]]:
        errs.append(f"{rel}: type {typ!r} does not match folder {parts[0]} (expected {FOLDER_TYPE[parts[0]]})")
    gen = fm.get("generated")
    if gen is not None:
        if not isinstance(gen, dict):
            errs.append(f"{rel}: generated must be a mapping")
        elif not _is_datetime_with_offset(gen.get("at")):
            errs.append(f"{rel}: generated.at must be an ISO 8601 datetime with offset (Z or +HH:MM)")
    ver = fm.get("verified")
    if ver is not None:
        for i, ev in enumerate(ver if isinstance(ver, list) else [ver]):
            if not isinstance(ev, dict) or not _is_datetime_with_offset(ev.get("at")):
                errs.append(f"{rel}: verified[{i}].at must be an ISO 8601 datetime with offset (Z or +HH:MM)")
    return errs


def _check_log(text: str) -> list[str]:
    errs = []
    if text.startswith("---"):
        errs.append("log.md: must not have front matter")
    days = []
    for ln in text.splitlines():
        if ln.startswith("## "):
            m = _DAY_RX.match(ln)
            if not m:
                errs.append(f"log.md: heading {ln!r} is not '## YYYY-MM-DD'")
                continue
            try:
                date.fromisoformat(m.group(1))
            except ValueError:
                errs.append(f"log.md: invalid date {m.group(1)!r}")
                continue
            days.append(m.group(1))
    if days != sorted(days, reverse=True):
        errs.append("log.md: date sections must be newest first")
    return errs


def check_bundle(gold: Path) -> list[str]:
    """OKF v0.3 conformance problems, one `"<rel>: <problem>"` per problem. Empty list = conformant."""
    errs = []
    gold = Path(gold)
    root_index = gold / "index.md"
    if not root_index.is_file():
        errs.append("index.md: missing")
    for p in sorted(gold.rglob("*.md")) if gold.is_dir() else []:
        rel_parts = p.relative_to(gold).parts
        if EXCLUDED_DIRS & set(rel_parts[:-1]) or any(x.startswith(".") for x in rel_parts):
            continue
        rel = "/".join(rel_parts)
        try:
            text = p.read_text()
        except UnicodeDecodeError:
            errs.append(f"{rel}: not valid UTF-8")
            continue
        if p.name == "log.md":
            errs += _check_log(text)
        elif p.name == "index.md":
            if len(rel_parts) == 1:
                try:
                    if not parse_front(text).get("okf_version"):
                        errs.append("index.md: missing okf_version")
                except (ValueError, yaml.YAMLError):
                    errs.append("index.md: missing front matter with okf_version")
            elif text.startswith("---"):
                errs.append(f"{rel}: index.md below the root must not have front matter")
        else:
            errs += _check_concept(rel, rel_parts, text)
    return errs


def _active(fm: dict) -> bool:
    return str(fm.get("status", "stable")).lower() not in INACTIVE_STATUS


def write_index(gold: Path) -> None:
    """Regenerate gold/index.md. Existing root front matter is kept; defaults fill the gaps."""
    gold = Path(gold)
    gold.mkdir(parents=True, exist_ok=True)
    head = {}
    if (gold / "index.md").is_file():
        head = _read_front(gold / "index.md")
    head.setdefault("okf_version", OKF_VERSION)
    head.setdefault("title", "agent-memory vault")
    head.setdefault("description", "Corrections, preferences, info and project notes that agents recall across sessions.")
    sections = []
    for folder in FOLDER_TYPE:
        bullets = []
        for p in sorted((gold / folder).glob("*.md")) if (gold / folder).is_dir() else []:
            fm = _read_front(p)
            if not _active(fm):
                continue
            desc = " ".join(str(fm.get("description", "")).split())
            bullets.append(f"* [{_title(p, fm)}](/{folder}/{p.name})" + (f" - {desc}" if desc else ""))
        if bullets:
            sections.append(f"# {folder.capitalize()}\n\n" + "\n".join(bullets))
    fm_text = yaml.safe_dump(head, sort_keys=False, allow_unicode=True, default_flow_style=False).rstrip()
    (gold / "index.md").write_text(f"---\n{fm_text}\n---\n\n" + "\n\n".join(sections) + ("\n" if sections else ""))


def append_log(gold: Path, day: str, lines: list[str]) -> None:
    """Add bullets to the `## <day>` section of gold/log.md, creating it at the top (newest first)."""
    gold = Path(gold)
    gold.mkdir(parents=True, exist_ok=True)
    path = gold / "log.md"
    text = path.read_text() if path.is_file() else "# Directory Update Log\n"
    bullets = [ln if ln.lstrip().startswith("*") else f"* **Update**: {ln}" for ln in lines]
    rows = text.rstrip("\n").split("\n")
    start = next((i for i, ln in enumerate(rows) if ln.strip() == f"## {day}"), None)
    if start is None:
        first = next((i for i, ln in enumerate(rows)
                      if (m := _DAY_RX.match(ln)) and m.group(1) < day), len(rows))
        rows[first:first] = [f"## {day}", *bullets, ""] if first < len(rows) else ["", f"## {day}", *bullets]
    else:
        end = next((i for i in range(start + 1, len(rows)) if rows[i].startswith("## ")), len(rows))
        while end > start + 1 and not rows[end - 1].strip():
            end -= 1
        rows[end:end] = bullets
    path.write_text("\n".join(rows).rstrip("\n") + "\n")
