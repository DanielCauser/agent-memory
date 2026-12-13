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
from agent_memory.okf import FOLDER_TYPE, now_iso

CODE_NAMES = ("tools", "bin", "pyproject.toml", "tests", ".venv")
CONCEPT_FOLDERS = ("corrections", "preferences", "info")
STATUS_MAP = {"active": "stable", "stable": "stable", "superseded": "deprecated", "deprecated": "deprecated",
              "archived": "deprecated", "done": "deprecated", "complete": "deprecated", "completed": "deprecated"}
_FRONT_NL_RX = re.compile(r"---\r?\n(.*?)\r?\n---\r?\n?", re.S)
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


def _read(p: Path) -> str:
    return p.read_bytes().decode("utf-8")  # keeps CRLF; raises UnicodeDecodeError


def _write(p: Path, text: str) -> None:
    p.write_bytes(text.encode("utf-8"))


def _as_list(v) -> list:
    if v is None:
        return []
    return list(v) if isinstance(v, (list, tuple)) else [v]


def _split(text: str) -> tuple[dict, str] | None:
    m = _FRONT_NL_RX.match(text)
    if not m:
        return None
    try:
        data = yaml.safe_load(m.group(1))
    except yaml.YAMLError:
        return None
    return (data, text[m.end():]) if isinstance(data, dict) else None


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


def _convert_concept(gold: Path, p: Path, fm: dict, body: str, status: str, problems: list[str]) -> str:
    folder, rel = p.parent.name, f"{p.parent.name}/{p.name}"
    out: dict = {"type": FOLDER_TYPE[folder], "title": _heading(body, str(fm.get("slug") or p.stem)),
                 "description": " ".join(_first_sentence(body).split()),
                 "tags": _as_list(fm.get("applies_to")), "status": status}
    if status == "deprecated":
        target = _superseded_target(gold, fm.get("superseded_by"))
        if target:
            out["superseded_by"] = target
        else:
            problems.append(f"{rel}: superseded_by {fm.get('superseded_by')!r} not found; dropped")
    sources = [dict(s) if isinstance(s, dict) else {"id": str(s)} for s in _as_list(fm.get("sources"))]
    for s in sources:
        s.setdefault("resource", "silver/unknown")
    skip = {"type", "title", "description", "tags", "status", "superseded_by", "sources", "updated", "generated"}
    out.update({"slug": p.stem, **{k: v for k, v in fm.items() if k not in skip and k != "slug"}})
    out["sources"] = sources
    for k in ("applies_to", "triggers"):
        if k in out:
            out[k] = _as_list(out[k])
    out["generated"] = {"by": BY, "at": _generated_at(fm.get("updated"))}
    return f"---\n{_dump(out)}---\n{okf.wikilinks_to_md(body, gold)}"


def _convert_project(gold: Path, p: Path, fm: dict, body: str, archived: bool) -> str:
    title = _heading(body, p.stem)
    plan_status = str(fm.get("status", ""))
    status = "stable" if not archived and plan_status in ACTIVE_PLAN else "deprecated"
    skip = {"type", "title", "description", "tags", "status", "plan_status", "updated", "generated"}
    out: dict = {"type": "Project", "title": title, "description": f"Plan {fm.get('plan_id', p.stem)}: {title}",
                 "tags": _as_list(fm.get("applies_to")), "status": status, "plan_status": plan_status,
                 **{k: v for k, v in fm.items() if k not in skip},
                 "generated": {"by": BY, "at": _generated_at(fm.get("updated"))}}
    if "applies_to" in out:
        out["applies_to"] = _as_list(out["applies_to"])
    return f"---\n{_dump(out)}---\n{okf.wikilinks_to_md(body, gold)}"


def _plan(gold: Path, problems: list[str], skipped: set[str]) -> dict[Path, str]:
    """Path -> new text for every legacy note. Already-OKF notes are skipped.

    A note that cannot be converted is left unchanged, reported in `problems` and added to `skipped`.
    """
    todo: dict[Path, str] = {}
    files = [(p, False) for f in CONCEPT_FOLDERS for p in sorted((gold / f).glob("*.md"))]
    files += [(p, False) for p in sorted((gold / "projects").glob("*.md"))]
    files += [(p, True) for p in sorted((gold / "projects" / "archive").glob("*.md"))]
    for p, archived in files:
        rel = str(p.relative_to(gold))
        try:
            parts = _split(_read(p))
        except UnicodeDecodeError:
            problems.append(f"{rel}: not valid UTF-8; left unchanged")
            skipped.add(rel)
            continue
        if parts is None:
            problems.append(f"{rel}: front matter missing or invalid; left unchanged")
            skipped.add(rel)
            continue
        fm, body = parts
        if fm.get("type") and fm.get("generated"):
            continue
        if p.parent.name in CONCEPT_FOLDERS:
            raw = str(fm.get("status", "active")).strip()
            status = STATUS_MAP.get(raw.lower())
            if status is None:
                problems.append(f"{rel}: status '{raw}' not understood; left unchanged")
                skipped.add(rel)
                continue
            todo[p] = _convert_concept(gold, p, fm, body, status, problems)
        else:
            todo[p] = _convert_project(gold, p, fm, body, archived)
    return todo


def _vault_check(root: Path) -> None:
    if not (root / "config.toml").is_file() or not (root / "gold").is_dir():
        raise MigrateError(f"{root} is not a vault (config.toml and gold/ needed). Check --root.")
    if not (root / ".git").exists():
        raise MigrateError(f"{root} has no git repository. Run `git init` there and commit gold/, then retry.")


def _staged_outside(root: Path, allowed: str) -> list[str]:
    out = _git(root, "diff", "--cached", "--name-only", "-z")
    return [f for f in out.split("\0") if f and f != allowed and not f.startswith(allowed.rstrip("/") + "/")]


def _restore_gold(root: Path) -> None:
    _git(root, "reset", "-q", "HEAD", "--", "gold", check=False)
    _git(root, "checkout", "-q", "--", "gold", check=False)
    _git(root, "clean", "-fdq", "--", "gold", check=False)


def migrate_vault(root: Path, dry_run: bool = False) -> MigrateReport:
    root = Path(root)
    _vault_check(root)
    gold = root / "gold"
    report = MigrateReport(leftover_code=[n + ("/" if (root / n).is_dir() else "")
                                          for n in CODE_NAMES if (root / n).exists()])
    if not dry_run:
        if _git(root, "status", "--porcelain", "-uall", "--", "gold").strip():
            raise MigrateError("gold/ has uncommitted changes. Commit or discard them, then run `pkm migrate` again.")
        staged = _staged_outside(root, "gold")
        if staged:
            raise MigrateError("The git index has staged changes outside gold/: " + ", ".join(staged[:5])
                               + ". Commit or unstage them, then run `pkm migrate` again.")
    skipped: set[str] = set()
    todo = _plan(gold, report.problems, skipped)
    report.converted = [str(p.relative_to(gold)) for p in todo]
    if dry_run or not todo:
        return report
    try:
        for p, text in todo.items():
            _write(p, text)
        okf.write_index(gold)
        okf.append_log(gold, date.today().isoformat(),
                       [f"* **Update**: migrated to OKF v0.3 ({len(todo)} notes)"])
        errs = [e for e in okf.check_bundle(gold) if not any(e.startswith(f"{r}:") for r in skipped)]
        if errs:
            raise MigrateError("The migrated vault is not valid OKF, so nothing was changed:\n"
                               + "\n".join(f"- {e}" for e in errs + report.problems))
        _git(root, "add", "-A", "--", "gold")
        _git(root, "commit", "-q", "-m", "docs(memory): migrate vault to OKF v0.3", "--", "gold")
    except BaseException as e:
        _restore_gold(root)
        if isinstance(e, (MigrateError, KeyboardInterrupt)) or not isinstance(e, Exception):
            raise
        raise MigrateError(f"Migration failed and gold/ was restored, nothing was committed: {e}") from e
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
    relp = str(path.relative_to(root))
    staged = _staged_outside(root, relp)
    if staged:
        raise MigrateError("The git index has staged changes outside this note: " + ", ".join(staged[:5])
                           + ". Commit or unstage them, then run `pkm verify` again.")
    try:
        parts = _split(_read(path))
    except UnicodeDecodeError:
        raise MigrateError(f"{path.relative_to(gold)}: not valid UTF-8.") from None
    if parts is None:
        raise MigrateError(f"{path.relative_to(gold)}: front matter missing or invalid.")
    fm, body = parts
    ver = fm.get("verified")
    ver = [] if ver is None else (ver if isinstance(ver, list) else [ver])
    fm["verified"] = [*ver, {"by": f"human:{who}", "at": now_iso()}]
    _write(path, f"---\n{_dump(fm)}---\n{body}")
    _git(root, "add", "--", relp)
    try:
        _git(root, "commit", "-q", "-m", f"docs(memory): verify {slug}", "--", relp)
    except subprocess.CalledProcessError as e:
        raise MigrateError(f"The commit failed: {(e.stderr or e.stdout or '').strip()}") from e
    return path
