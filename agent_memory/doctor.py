"""`pkm doctor`, `pkm instructions` and `pkm hook`: check the setup and print wiring text."""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from agent_memory import schedule
from agent_memory.config import load_config, resolve_root
from agent_memory.guard import check_vault, protected_folder
from agent_memory.init import _hook_text, hooks_path_warning
from agent_memory.okf import check_bundle
from agent_memory.presets import FORBIDDEN_FLAGS, PRESETS, allowlist_snippet
from agent_memory.resources import data_text

STALE_HOURS = 48
NOT_VAULT = "Not a vault. Run `pkm init`."

# Seams that the CLI passes to run_checks. Tests replace them.
_default_run = subprocess.run
_default_which = shutil.which


def _default_home() -> Path | None:
    return None


@dataclass
class Check:
    name: str
    ok: bool
    detail: str
    level: str = "error"  # "error" | "warn"


def _is_vault(root: Path) -> bool:
    return (root / "config.toml").is_file() and (root / "gold" / "index.md").is_file()


def _first_problems(problems: list[str], n: int = 3) -> str:
    more = f" (+{len(problems) - n} more)" if len(problems) > n else ""
    return "; ".join(problems[:n]) + more


def _check_git(which) -> Check:
    found = which("git")
    return Check("git", bool(found), found or "git is not on PATH. Install git.")


def _check_vault_exists(root: Path) -> Check:
    if _is_vault(root):
        return Check("vault", True, str(root))
    return Check("vault", False, f"{NOT_VAULT} Looked for config.toml and gold/index.md in {root}.")


def _check_guard(root: Path) -> Check:
    try:
        allowed = load_config(root).allowed_remotes
    except Exception:  # noqa: BLE001  (a malformed config is reported elsewhere)
        allowed = []
    problems = check_vault(root, allowed)
    return Check("guard", not problems, _first_problems(problems, 10) if problems else "vault is safe")


def _check_protected(root: Path) -> Check:
    folder = protected_folder(root)
    if folder:
        return Check("protected folder", False,
                     f"The vault is inside ~/{folder}. macOS can block scheduled runs there.", "warn")
    return Check("protected folder", True, "vault is not in a protected folder", "warn")


def _check_hook(root: Path) -> Check:
    hook = root / ".git" / "hooks" / "pre-push"
    if not hook.is_file():
        return Check("pre-push hook", False, "The hook is missing. Run `pkm init` to install it.")
    if not os.access(hook, os.X_OK):
        return Check("pre-push hook", False, "The hook is not executable. Run `pkm init` to fix it.")
    marker = "@@PKM@@"
    expected = re.escape(_hook_text(root, pkm=marker)).replace(re.escape(marker), r"\S.*?")
    if not re.fullmatch(expected, hook.read_text(), re.S):
        return Check("pre-push hook", False, "The hook differs from the expected text. Run `pkm init` to reset it.", "warn")
    inactive = hooks_path_warning(root)
    if inactive:
        return Check("pre-push hook", False, inactive, "warn")
    return Check("pre-push hook", True, "installed")


def _binary(cmd: str) -> str:
    argv = shlex.split(cmd)
    return argv[0] if argv else ""


def _check_binaries(root: Path, which) -> Check:
    cfg = load_config(root)
    missing, found = [], []
    for stage, cmd in (("extract", cfg.extract_cmd), ("merge", cfg.merge_cmd)):
        exe = _binary(cmd)
        (found if exe and which(exe) else missing).append(f"{stage} command '{exe}'")
    if missing:
        return Check("binaries", False, "Not on PATH: " + ", ".join(missing) + ".")
    return Check("binaries", True, ", ".join(found))


def _check_merge_edits(root: Path) -> Check:
    cmd = load_config(root).merge_cmd
    argv = shlex.split(cmd)
    exe = Path(argv[0]).name if argv else ""
    name = "merge permissions"
    ok_text = "The merge command is set up to edit files only in gold/."
    if "claude" in exe:
        bad = [a for a in argv if any(f in a for f in FORBIDDEN_FLAGS)]
        if bad:
            return Check(name, False, f"The merge command sets {bad[0]}. It must edit files only in gold/. "
                         "Remove it from the merge cmd in config.toml.")
        return Check(name, True, ok_text)
    if "codex" in exe:
        if "workspace-write" in argv:
            return Check(name, True, ok_text)
        return Check(name, False, "The codex merge command lacks --sandbox workspace-write. "
                     "It may edit files outside gold/.", "warn")
    return Check(name, False, f"{exe or 'The merge command'} has no per-folder edit limit. "
                 "The merge stage checks that writes stay in gold/.", "warn")


def _check_schedule(run, home, platform) -> Check:
    try:
        text = schedule.status(run=run, home=home, platform=platform)
    except schedule.ScheduleError as e:
        return Check("schedule", False, str(e), "warn")
    if "not installed" in text:
        return Check("schedule", False, text, "warn")
    if "installed" not in text or "not loaded" in text or "not enabled" in text:
        return Check("schedule", False, f"{text} Run `pkm schedule install` again.", "warn")
    return Check("schedule", True, text, "warn")


def _check_last_run(root: Path, now: float) -> Check:
    runs = root / ".state" / "runs.jsonl"
    text = runs.read_text() if runs.is_file() else ""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return Check("last run", False, "no runs yet. Run `pkm run`.", "warn")
    bad = Check("last run", False, "runs.jsonl has a malformed last row.", "warn")
    try:
        try:
            row = json.loads(lines[-1])
        except ValueError:
            if text.endswith("\n") or len(lines) == 1:
                return bad
            row = json.loads(lines[-2])  # the last line is a partial write
        status, ts = row["status"], row["ts"]
        when = datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    except (ValueError, KeyError, TypeError, AttributeError):
        return bad
    if status == "error":
        return Check("last run", False, f"last run failed at {ts}: {row.get('error')}", "warn")
    age = (now - when) / 3600
    if age > STALE_HOURS:
        return Check("last run", False, f"last run was {age:.0f} h ago ({ts}).", "warn")
    return Check("last run", True, f"{status} at {ts}", "warn")


def _check_okf(root: Path) -> Check:
    problems = check_bundle(root / "gold")
    return Check("OKF conformance", not problems, _first_problems(problems) if problems else "gold/ conforms to OKF")


def run_checks(root: Path, *, run=subprocess.run, home: Path | None = None, platform: str | None = None,
               which=shutil.which, now: float | None = None) -> list[Check]:
    """Run every check. Never raises: an exception becomes a failed Check."""
    root = Path(root).expanduser().resolve()
    now = time.time() if now is None else now
    vault = _is_vault(root)
    # (name, level, needs_vault, fn)
    plan = [
        ("git", "error", False, lambda: _check_git(which)),
        ("vault", "error", False, lambda: _check_vault_exists(root)),
        ("guard", "error", True, lambda: _check_guard(root)),
        ("protected folder", "warn", False, lambda: _check_protected(root)),
        ("pre-push hook", "error", True, lambda: _check_hook(root)),
        ("binaries", "error", True, lambda: _check_binaries(root, which)),
        ("merge permissions", "warn", True, lambda: _check_merge_edits(root)),
        ("schedule", "warn", False, lambda: _check_schedule(run, home, platform)),
        ("last run", "warn", True, lambda: _check_last_run(root, now)),
        ("OKF conformance", "error", True, lambda: _check_okf(root)),
    ]
    out = []
    for name, level, needs_vault, fn in plan:
        if needs_vault and not vault:
            out.append(Check(name, False, NOT_VAULT, level))
            continue
        try:
            out.append(fn())
        except Exception as e:  # noqa: BLE001
            out.append(Check(name, False, f"check failed: {type(e).__name__}: {e}", level))
    return out


def _label(c: Check) -> str:
    return "OK" if c.ok else ("WARN" if c.level == "warn" else "FAIL")


def _cmd_doctor(root_flag, as_json: bool) -> int:
    root = resolve_root(root_flag)
    checks = run_checks(root, run=_default_run, home=_default_home(), which=_default_which)
    if as_json:
        print(json.dumps([asdict(c) for c in checks], indent=2))
    else:
        for c in checks:
            print(f"{_label(c)} {c.name}: {c.detail}")
    return 1 if any(c.level == "error" and not c.ok for c in checks) else 0


def _cmd_instructions() -> int:
    print(data_text("instruction-stub.md"), end="")
    return 0


def _cmd_hook(harness: str) -> int:
    print(PRESETS[harness].hook_doc)
    print(allowlist_snippet(harness), end="")
    return 0
