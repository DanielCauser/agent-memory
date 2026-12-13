"""Plan registry (JSON) -> gold/projects notes. Optional stage.

The registry is a JSON file `{"plans": [{"id", "status", "title", "repo", "branch", "worktree",
"plan_file", "updated"}]}`. Its path comes from PKM_REGISTRY or config `projects_registry`. When
neither is set, or the file does not exist, the stage does nothing.

One note per active plan (in-progress, planned) at gold/projects/<id>.md. Properties are rewritten from
the registry on every sync; the body below the `<!-- merged-context -->` marker belongs to the merge
step and is never touched. A plan that turns inactive has its existing note moved to
gold/projects/archive/ (no note is created for plans never seen active). Idempotent.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import date, datetime, timezone
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from agent_memory.config import load_config
from agent_memory.extract import scope_for
from agent_memory.okf import now_iso, parse_front, write_index

MARKER = "<!-- merged-context -->"
ACTIVE = {"in-progress", "planned"}


@dataclass
class SyncResult:
    created: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    archived: list[str] = field(default_factory=list)


def _generated_at(plan: dict, existing: Path | None) -> str:
    """Deterministic: from registry `updated`, else the existing note's value, else now."""
    raw = plan.get("updated")
    if raw:
        raw = str(raw).strip()
        try:
            if "T" in raw:
                dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                if dt.tzinfo is not None:
                    dt = dt.astimezone(timezone.utc)
                return dt.strftime("%Y-%m-%dT%H:%M:%SZ")
            return date.fromisoformat(raw).strftime("%Y-%m-%dT00:00:00Z")
        except ValueError:
            pass
    if existing is not None:
        try:
            at = (parse_front(existing.read_text()).get("generated") or {}).get("at")
            if at:
                return str(at)
        except (OSError, ValueError, yaml.YAMLError, AttributeError):
            pass
    return now_iso()


def _head(plan: dict, scope: str, at: str, archived: bool = False) -> str:
    title = str(plan.get("title") or plan["id"]).replace("\n", " ")
    applies = [Path(plan["repo"]).name] if plan.get("repo") else []
    props = {
        "type": "Project", "title": title, "description": f"Plan {plan['id']}: {title}",
        "status": "deprecated" if archived else "stable", "tags": applies,
        "generated": {"by": "agent-memory/projects", "at": at},
        "category": "project", "scope": scope, "plan_status": plan["status"], "plan_id": plan["id"],
        "repo": plan.get("repo") or "", "branch": plan.get("branch") or "", "worktree": plan.get("worktree") or "",
        "plan_file": plan.get("plan_file") or "", "applies_to": applies,
    }
    fm = yaml.safe_dump(props, sort_keys=False, allow_unicode=True, default_flow_style=False, width=10_000)
    return f"---\n{fm}---\n\n# {title}\n\n"


def _split(text: str) -> tuple[str, str | None]:
    """(everything up to and including the marker, tail after it) ; tail None if there is no marker."""
    i = text.find(MARKER)
    if i < 0:
        return text, None
    return text[:i], text[i + len(MARKER):]


def _write(path: Path, plan: dict, scope: str, tail: str, archived: bool = False, prior: Path | None = None) -> bool:
    at = _generated_at(plan, prior if prior is not None else path if path.exists() else None)
    new = _head(plan, scope, at, archived) + MARKER + tail
    if path.exists() and path.read_text() == new:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(new)
    return True


def sync_projects(registry: Path, gold: Path) -> SyncResult:
    cfg = load_config()
    plans = json.loads(Path(registry).read_text())["plans"]
    pdir = Path(gold) / "projects"
    adir = pdir / "archive"
    res = SyncResult()
    for plan in plans:
        slug = plan["id"]
        live, arch = pdir / f"{slug}.md", adir / f"{slug}.md"
        scope = scope_for(cfg, plan.get("repo") or "")
        if plan["status"] in ACTIVE:
            src = live if live.exists() else arch if arch.exists() else None
            tail = _split(src.read_text())[1] if src else None
            tail = "\n" if tail is None else tail
            existed = src is not None
            changed = _write(live, plan, scope, tail, prior=src)
            if src is arch:
                arch.unlink()
                changed = True
            if not existed:
                res.created.append(slug)
            elif changed:
                res.updated.append(slug)
        else:
            if live.exists():
                tail = _split(live.read_text())[1] or "\n"
                _write(arch, plan, scope, tail, True, prior=live)
                live.unlink()
                res.archived.append(slug)
            elif arch.exists():
                _write(arch, plan, scope, _split(arch.read_text())[1] or "\n", True)
    return res


def _commit_sync(root: Path, r: SyncResult) -> None:
    """Commit only gold/projects and gold/index.md so merge's clean-gold guard passes. No-op when nothing changed."""
    from agent_memory.merge import _git  # lazy: merge imports MARKER from this module

    write_index(root / "gold")
    paths = [p for p in ("gold/projects", "gold/index.md") if (root / p).exists()]
    if not _git(root, "status", "--porcelain", "-uall", "--", *paths, check=False).strip():
        return
    _git(root, "add", "--", *paths)
    _git(root, "commit", "-q", "-m",
         f"docs(memory): sync project notes ({len(r.created)} created, {len(r.updated)} updated, "
         f"{len(r.archived)} archived)", "--", *paths)


def main() -> int:
    cfg = load_config()
    raw = os.environ.get("PKM_REGISTRY") or cfg.projects_registry
    registry = Path(raw).expanduser() if raw else None
    if registry is None or not registry.exists():
        print("projects: no registry configured, skipped")
        return 0
    r = sync_projects(registry, cfg.root / "gold")
    print(f"projects: created={len(r.created)} updated={len(r.updated)} archived={len(r.archived)}")
    _commit_sync(cfg.root, r)
    return 0


if __name__ == "__main__":
    sys.exit(main())
