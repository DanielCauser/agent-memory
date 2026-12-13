"""`pkm migrate` (legacy vault -> OKF v0.3, in place) and `pkm verify` (human review stamp).

Migration is conservative: gold/ must be clean first, so one commit holds every change and
`git revert` undoes it. Notes are never deleted. Notes that are already OKF stay byte-identical.
"""
from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import yaml

from agent_memory import okf
from agent_memory.merge import _git
from agent_memory.notes import _first_sentence
from agent_memory.okf import FOLDER_TYPE, _FRONT_RX, now_iso, parse_front

CODE_NAMES = ("tools", "bin", "pyproject.toml", "tests", ".venv")
CONCEPT_FOLDERS = ("corrections", "preferences", "info")
STATUS_MAP = {"active": "stable", "stable": "stable", "superseded": "deprecated", "deprecated": "deprecated"}
ACTIVE_PLAN = {"in-progress", "planned"}
BY = "agent-memory/migrate"
_SUPERSEDED_RX = re.compile(r"^\s*\[\[([^\]|]+)(?:\|[^\]]*)?\]\]\s*$")
_ABS_RX = re.compile(r"^/(?:corrections|preferences|info)/[^/]+\.md$")


class MigrateError(Exception):
    """The migration cannot run or was rolled back. The message says why."""


@dataclass
class MigrateReport:
    converted: list[str] = field(default_factory=list)
    leftover_code: list[str] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)


def _dump(fm: dict) -> str:
    return yaml.safe_dump(fm, sort_keys=False, allow_unicode=True, width=10_000)


def _split(text: str) -> tuple[dict, str] | None:
    m = _FRONT_RX.match(text)
    if not m:
        return None
    try:
        return parse_front(text), text[m.end():]
    except (ValueError, yaml.YAMLError):
        return None


def _heading(body: str, fallback: str) -> str:
    for ln in body.splitlines():
        if ln.startswith("# "):
            return ln[2:].strip()
    return fallback


def _generated_at(updated) -> str:
    try:
        return date.fromisoformat(str(updated)[:10]).isoformat() + "T00:00:00Z"
    except ValueError:
        return now_iso()


def _find_slug(gold: Path, slug: str) -> str | None:
    for folder in CONCEPT_FOLDERS:
        if (gold / folder / f"{slug}.md").is_file():
            return f"/{folder}/{slug}.md"
    return None


def _superseded_target(gold: Path, raw) -> str | None:
    text = str(raw or "").strip()
    if _ABS_RX.match(text):
        return text
    m = _SUPERSEDED_RX.match(text)
    return _find_slug(gold, (m.group(1) if m else text).strip())


def _convert_concept(gold: Path, p: Path, fm: dict, body: str, problems: list[str]) -> str:
    folder, rel = p.parent.name, f"{p.parent.name}/{p.name}"
    status = STATUS_MAP.get(str(fm.get("status", "active")).lower(), "stable")
    out: dict = {"type": FOLDER_TYPE[folder], "title": _heading(body, str(fm.get("slug") or p.stem)),
                 "description": " ".join(_first_sentence(body).split()),
                 "tags": list(fm.get("applies_to") or []), "status": status}
    if status == "deprecated":
        target = _superseded_target(gold, fm.get("superseded_by"))
        if target:
            out["superseded_by"] = target
        else:
            problems.append(f"{rel}: superseded_by {fm.get('superseded_by')!r} not found; dropped")
    sources = [dict(s) if isinstance(s, dict) else {"id": str(s)} for s in fm.get("sources") or []]
    for s in sources:
        s.setdefault("resource", "silver/unknown")
    skip = {"type", "title", "description", "tags", "status", "superseded_by", "sources", "updated", "generated"}
    out.update({"slug": p.stem, **{k: v for k, v in fm.items() if k not in skip and k != "slug"}})
    out["sources"] = sources
    out["generated"] = {"by": BY, "at": _generated_at(fm.get("updated"))}
    return f"---\n{_dump(out)}---\n{okf.wikilinks_to_md(body, gold)}"


def _convert_project(gold: Path, p: Path, fm: dict, body: str, archived: bool) -> str:
    title = _heading(body, p.stem)
    plan_status = str(fm.get("status", ""))
    status = "stable" if not archived and plan_status in ACTIVE_PLAN else "deprecated"
    skip = {"type", "title", "description", "tags", "status", "plan_status", "updated", "generated"}
    out: dict = {"type": "Project", "title": title, "description": f"Plan {fm.get('plan_id', p.stem)}: {title}",
                 "tags": list(fm.get("applies_to") or []), "status": status, "plan_status": plan_status,
                 **{k: v for k, v in fm.items() if k not in skip},
                 "generated": {"by": BY, "at": _generated_at(fm.get("updated"))}}
    return f"---\n{_dump(out)}---\n{okf.wikilinks_to_md(body, gold)}"


def _plan(gold: Path, problems: list[str]) -> dict[Path, str]:
    """Path -> new text for every legacy note. Already-OKF notes are skipped."""
    todo: dict[Path, str] = {}
    files = [(p, False) for f in CONCEPT_FOLDERS for p in sorted((gold / f).glob("*.md"))]
    files += [(p, False) for p in sorted((gold / "projects").glob("*.md"))]
    files += [(p, True) for p in sorted((gold / "projects" / "archive").glob("*.md"))]
    for p, archived in files:
        rel = str(p.relative_to(gold))
        parts = _split(p.read_text())
        if parts is None:
            problems.append(f"{rel}: front matter missing or invalid; left unchanged")
            continue
        fm, body = parts
        if fm.get("type") and fm.get("generated"):
            continue
        if p.parent.name in CONCEPT_FOLDERS:
            todo[p] = _convert_concept(gold, p, fm, body, problems)
        else:
            todo[p] = _convert_project(gold, p, fm, body, archived)
    return todo


def _vault_check(root: Path) -> None:
    if not (root / "config.toml").is_file() or not (root / "gold").is_dir():
        raise MigrateError(f"{root} is not a vault (config.toml and gold/ needed). Check --root.")
    if not (root / ".git").exists():
        raise MigrateError(f"{root} has no git repository. Run `git init` there and commit gold/, then retry.")


def migrate_vault(root: Path, dry_run: bool = False) -> MigrateReport:
    root = Path(root)
    _vault_check(root)
    gold = root / "gold"
    report = MigrateReport(leftover_code=[n + ("/" if (root / n).is_dir() else "")
                                          for n in CODE_NAMES if (root / n).exists()])
    if not dry_run and _git(root, "status", "--porcelain", "-uall", "--", "gold").strip():
        raise MigrateError("gold/ has uncommitted changes. Commit or discard them, then run `pkm migrate` again.")
    todo = _plan(gold, report.problems)
    report.converted = [str(p.relative_to(gold)) for p in todo]
    if dry_run or not todo:
        return report
    for p, text in todo.items():
        p.write_text(text)
    okf.write_index(gold)
    okf.append_log(gold, date.today().isoformat(),
                   [f"* **Update**: migrated to OKF v0.3 ({len(todo)} notes)"])
    errs = okf.check_bundle(gold)
    if errs:
        _git(root, "checkout", "-q", "--", "gold", check=False)
        _git(root, "clean", "-fdq", "--", "gold", check=False)
        raise MigrateError("The migrated vault is not valid OKF, so nothing was changed:\n"
                           + "\n".join(f"- {e}" for e in errs))
    _git(root, "add", "-A", "--", "gold")
    _git(root, "commit", "-q", "-m", "docs(memory): migrate vault to OKF v0.3")
    return report


def format_report(report: MigrateReport, dry_run: bool = False) -> str:
    n = len(report.converted)
    lines = [f"Would convert {n} notes." if dry_run else f"Converted {n} notes to OKF v0.3."]
    lines += [f"- {c}" for c in report.converted]
    if report.problems:
        lines.append("Problems:")
        lines += [f"- {p}" for p in report.problems]
    if report.leftover_code:
        lines.append("Code files remain in the vault root: " + ", ".join(report.leftover_code) + ".")
        lines.append("Remove them yourself so the guard passes. Nothing is deleted automatically.")
    return "\n".join(lines)


def verify_note(root: Path, slug: str, who: str | None = None) -> Path:
    root = Path(root)
    gold = root / "gold"
    matches = [gold / f / f"{slug}.md" for f in CONCEPT_FOLDERS if (gold / f / f"{slug}.md").is_file()]
    if not matches:
        raise MigrateError(f"No note '{slug}' in corrections, preferences or info.")
    if len(matches) > 1:
        raise MigrateError(f"'{slug}' is in more than one folder: "
                           + ", ".join(str(m.relative_to(gold)) for m in matches) + ". Rename one first.")
    if not who:
        who = "-".join(_git(root, "config", "user.name", check=False).strip().lower().split())
    if not who:
        raise MigrateError("No reviewer name. Pass --as ID or set `git config user.name`.")
    path = matches[0]
    parts = _split(path.read_text())
    if parts is None:
        raise MigrateError(f"{path.relative_to(gold)}: front matter missing or invalid.")
    fm, body = parts
    ver = fm.get("verified")
    ver = [] if ver is None else (ver if isinstance(ver, list) else [ver])
    fm["verified"] = [*ver, {"by": f"human:{who}", "at": now_iso()}]
    path.write_text(f"---\n{_dump(fm)}---\n{body}")
    _git(root, "add", "--", str(path.relative_to(root)))
    try:
        _git(root, "commit", "-q", "-m", f"docs(memory): verify {slug}")
    except subprocess.CalledProcessError as e:
        raise MigrateError(f"The commit failed: {(e.stderr or e.stdout or '').strip()}") from e
    return path
