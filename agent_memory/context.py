"""pkm context: scoped push of notes whose applies_to matches the working directory."""
from __future__ import annotations

import subprocess
from pathlib import Path

from agent_memory.notes import load_notes, log_usage, recency, render

ORDER = {"correction": 0, "preference": 1, "info": 2, "project": 3}
ACTIVE_PROJECT = {"in-progress", "planned"}
GENERIC = {"projects", "documents", "desktop", "downloads", "src", "repos"}


def _generic(name: str) -> bool:
    return name in GENERIC or name.endswith("-worktrees")


def _git(cwd: Path, *args: str) -> str:
    try:
        r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


def _names(cwd: Path, home: Path) -> set[str]:
    """cwd basename, git toplevel and main-repo basenames, non-generic parents strictly below home."""
    names = set()
    if cwd != home and cwd.name:
        names.add(cwd.name.lower())
    top = _git(cwd, "rev-parse", "--show-toplevel")
    if top:
        names.add(Path(top).name.lower())
    common = _git(cwd, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if common and Path(common).name == ".git":
        names.add(Path(common).parent.name.lower())
    try:
        rel = cwd.relative_to(home)
    except ValueError:
        rel = None
    if rel is not None:
        names.update(part.lower() for part in rel.parts[:-1])
    return {n for n in names if n and not _generic(n)}


def context(cwd: Path, gold: Path, max_chars: int = 1000, home: Path | None = None) -> str:
    cwd = Path(cwd).resolve() if Path(cwd).exists() else Path(cwd)
    home = Path(home if home is not None else Path.home())
    home = home.resolve() if home.exists() else home
    names = _names(cwd, home)
    hits = [n for n in load_notes(gold) if names & set(n.values("applies_to"))
            and (n.fm.get("category") != "project" or str(n.fm.get("status", "")).lower() in ACTIVE_PROJECT)]
    hits.sort(key=lambda n: (ORDER.get(n.fm.get("category"), 9), -recency(n), n.rel))
    log_usage(gold.parent, cwd=str(cwd), query=None, notes=[n.rel for n in hits])
    return render(hits, max_chars)
