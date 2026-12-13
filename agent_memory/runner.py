"""`pkm run`: the daily pipeline. Lock, harvest, extract, projects, merge, then one summary row.

A failing stage stops the rest. Extract `skipped` (model server down) is not a failure.
"""
from __future__ import annotations

import contextlib
import os
import re
import shutil
import sys
import time
import traceback
from datetime import datetime
from pathlib import Path

STALE_LOCK_SECONDS = 6 * 3600


def _version_key(p: Path) -> tuple:
    return tuple(int(x) for x in re.findall(r"\d+", p.parent.parent.name))


def _fnm_bin() -> str | None:
    base = Path.home() / ".local" / "share" / "fnm" / "node-versions"
    dirs = [d for d in base.glob("*/installation/bin") if d.is_dir()]
    if not dirs:
        return None
    return str(max(dirs, key=_version_key))


def _extended_path() -> str:
    home = Path.home()
    parts = [os.environ.get("PKM_EXTRA_PATH", ""), str(home / ".local" / "bin"),
             "/opt/homebrew/bin", "/usr/local/bin", _fnm_bin() or "", os.environ.get("PATH", "")]
    return os.pathsep.join(p for p in parts if p)


@contextlib.contextmanager
def _env(root: Path):
    """Set PKM_ROOT, PKM_BATCH, PATH. Drop ANTHROPIC_API_KEY. Restore all on exit."""
    keys = ("PKM_ROOT", "PKM_BATCH", "PATH", "ANTHROPIC_API_KEY")
    saved = {k: os.environ.get(k) for k in keys}
    try:
        os.environ["PATH"] = _extended_path()
        os.environ["PKM_ROOT"] = str(root)
        os.environ["PKM_BATCH"] = "1"
        os.environ.pop("ANTHROPIC_API_KEY", None)
        yield
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _offset(runs: Path) -> int:
    return len(runs.read_text().splitlines()) if runs.exists() else 0


def _acquire(lock: Path) -> bool:
    try:
        os.mkdir(lock)
        return True
    except FileExistsError:
        pass
    try:
        age = time.time() - lock.stat().st_mtime
    except OSError:
        age = 0
    if age <= STALE_LOCK_SECONDS:
        return False
    print("stale lock (>6h), retaking", file=sys.stderr)
    stale = lock.with_name(f"{lock.name}.stale.{os.getpid()}")
    try:
        os.rename(lock, stale)  # atomic: one mover wins
        shutil.rmtree(stale, ignore_errors=True)
    except OSError:
        pass
    try:
        os.mkdir(lock)
        return True
    except OSError:
        return False


def _stages() -> list:
    from agent_memory import extract, harvest, merge, projects
    return [("harvest", lambda: harvest.main([])), ("extract", extract.main),
            ("projects", projects.main), ("merge", lambda: merge.main([]))]


def _check_root(root: Path) -> list[str]:
    """Return reasons the root is not a safe vault. Empty list means go."""
    from agent_memory.config import load_config
    from agent_memory.guard import check_vault
    if not ((root / "config.toml").is_file() and (root / "gold" / "index.md").is_file()):
        return [f"Not a vault: {root}. Run `pkm init`."]
    try:
        cfg = load_config(root)
    except Exception as e:  # noqa: BLE001
        return [f"Bad config in {root / 'config.toml'}: {e}. Fix the file."]
    return check_vault(root, cfg.allowed_remotes)


def run_pipeline(root: Path) -> int:
    from agent_memory.daily_summary import summarize
    root = Path(root).expanduser().resolve()
    problems = _check_root(root)
    if problems:
        for p in problems:
            print(p, file=sys.stderr)
        return 1
    state = root / ".state"
    logs = state / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    lock = state / "lock"
    runs = state / "runs.jsonl"
    with _env(root):
        if not _acquire(lock):
            row = summarize(root, _offset(runs), lock_held=True)
            print(f"daily {row.status}: {row.error or ''}")
            return 1
        try:
            offset = _offset(runs)
            now = lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S")  # noqa: E731
            failed = None
            with open(logs / f"daily-{datetime.now():%Y-%m-%d}.log", "a") as log:
                log.write(f"=== {now()} start\n"
                          f"pi: {shutil.which('pi') or 'NOT FOUND'}\n"
                          f"claude: {shutil.which('claude') or 'NOT FOUND'}\n")
                log.flush()
                with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
                    for name, fn in _stages():
                        print(f"=== {now()} {name}", flush=True)
                        try:
                            rc = fn()
                        except KeyboardInterrupt:
                            print(f"stage {name} interrupted", flush=True)
                            summarize(root, offset, failed=name)
                            raise
                        except BaseException:  # noqa: BLE001  (SystemExit counts as a failed stage)
                            traceback.print_exc()
                            rc = 1
                        if rc:
                            print(f"stage {name} failed rc={rc}", flush=True)
                            failed = name
                            break
                    row = summarize(root, offset, failed=failed)
                    print(f"daily {row.status}: {row.error or ''}", flush=True)
            return 1 if failed or row.status == "error" else 0
        finally:
            shutil.rmtree(lock, ignore_errors=True)
