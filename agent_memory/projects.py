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
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from agent_memory.config import load_config
from agent_memory.extract import scope_for

MARKER = "<!-- merged-context -->"
ACTIVE = {"in-progress", "planned"}


@dataclass
class SyncResult:
    created: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    archived: list[str] = field(default_factory=list)


def _head(plan: dict, scope: str) -> str:
    props = {
        "category": "project", "scope": scope, "status": plan["status"], "plan_id": plan["id"],
        "repo": plan.get("repo") or "", "branch": plan.get("branch") or "", "worktree": plan.get("worktree") or "",
        "plan_file": plan.get("plan_file") or "", "updated": plan.get("updated") or "",
        "applies_to": [Path(plan["repo"]).name] if plan.get("repo") else [],
    }
    fm = yaml.safe_dump(props, sort_keys=False, allow_unicode=True, default_flow_style=False, width=10_000)
    title = str(plan.get("title") or plan["id"]).replace("\n", " ")
    return f"---\n{fm}---\n\n# {title}\n\n"


def _split(text: str) -> tuple[str, str | None]:
    """(everything up to and including the marker, tail after it) ; tail None if there is no marker."""
    i = text.find(MARKER)
    if i < 0:
        return text, None
    return text[:i], text[i + len(MARKER):]


def _write(path: Path, plan: dict, scope: str, tail: str) -> bool:
    new = _head(plan, scope) + MARKER + tail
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
            changed = _write(live, plan, scope, tail)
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
                _write(arch, plan, scope, tail)
                live.unlink()
                res.archived.append(slug)
            elif arch.exists():
                _write(arch, plan, scope, _split(arch.read_text())[1] or "\n")
    return res


def _commit_sync(root: Path, r: SyncResult) -> None:
    """Commit only gold/projects so merge's clean-gold guard passes. No-op when nothing changed."""
    from agent_memory.merge import _git  # lazy: merge imports MARKER from this module

    if not _git(root, "status", "--porcelain", "-uall", "--", "gold/projects", check=False).strip():
        return
    _git(root, "add", "--", "gold/projects")
    _git(root, "commit", "-q", "-m",
         f"docs(memory): sync project notes ({len(r.created)} created, {len(r.updated)} updated, "
         f"{len(r.archived)} archived)", "--", "gold/projects")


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
