"""`pkm init`: create a vault (config, gold bundle, git repo, pre-push hook, first commit)."""
from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

from agent_memory.config import load_config
from agent_memory.guard import check_vault, protected_folder
from agent_memory.okf import append_log, now_iso, write_index
from agent_memory.presets import PRESETS
from agent_memory.resources import data_text

FOLDERS = ("corrections", "preferences", "info", "projects")


class InitError(Exception):
    """The vault cannot be created. The message says why and what to do."""


def _pkm_cmd() -> str:
    """Shell-quoted command that runs pkm."""
    found = shutil.which("pkm")
    if found:
        return shlex.quote(str(Path(found).absolute()))
    argv0 = Path(sys.argv[0])
    if argv0.name == "pkm" and argv0.is_file():
        return shlex.quote(str(argv0.resolve()))
    return f"{shlex.quote(sys.executable)} -m agent_memory.pkm"


def _toml_str(value: str) -> str:
    return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _config_text(harness: str) -> str:
    preset = PRESETS[harness]
    out, table = [], ""
    for line in data_text("config.template.toml").splitlines():
        m = re.match(r"^\[(\w+)\]", line)
        if m:
            table = m.group(1)
        elif line.startswith("cmd = ") and table in ("extract", "merge"):
            line = f"cmd = {_toml_str(getattr(preset, table + '_cmd'))}"
        out.append(line)
    return "\n".join(out) + "\n"


def _hook_text(root: Path, pkm: str | None = None) -> str:
    return (data_text("pre-push").replace("__PKM__", pkm if pkm is not None else _pkm_cmd())
            .replace("__ROOT__", shlex.quote(str(root))))


def _install_hook(root: Path) -> None:
    hook = root / ".git" / "hooks" / "pre-push"
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text(_hook_text(root))
    hook.chmod(0o755)


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True)


def hooks_path_warning(root: Path) -> str | None:
    """Warn if git reads hooks from another folder, so the pre-push hook never runs."""
    out = _git(root, "config", "--get", "core.hooksPath")
    value = out.stdout.strip() if out.returncode == 0 else ""
    if not value:
        return None
    target = Path(value).expanduser()
    if not target.is_absolute():
        target = root / target
    try:
        if target.resolve() == (root / ".git" / "hooks").resolve():
            return None
    except (OSError, RuntimeError):
        pass
    return (f"git core.hooksPath is {value}. The pre-push hook is inactive. "
            "Run `git config --unset core.hooksPath` in the vault, or copy the hook into that folder.")


def _is_vault(root: Path) -> bool:
    return (root / "config.toml").is_file() and (root / "gold" / "index.md").is_file()


def _has_content(root: Path) -> bool:
    """True if root holds anything but an early `.state/usage.jsonl` (written by a read before init)."""
    for p in root.iterdir():
        if p.name == ".state" and p.is_dir() and {c.name for c in p.iterdir()} <= {"usage.jsonl"}:
            continue
        return True
    return False


def init_vault(root: Path, harness: str = "claude") -> list[str]:
    """Create the vault at root. Return warnings. Raise InitError if it is unsafe or not empty."""
    if harness not in PRESETS:
        raise InitError(f"Unknown harness '{harness}'. Choose one of: {', '.join(sorted(PRESETS))}.")
    root = Path(root).expanduser().resolve()
    if root.is_dir() and _is_vault(root):
        try:
            allowed = load_config(root).allowed_remotes
        except Exception:  # noqa: BLE001  (malformed config: no allowlist)
            allowed = []
        problems = check_vault(root, allowed)
        if problems:
            raise InitError("The vault is not safe:\n" + "\n".join(f"- {p}" for p in problems))
        if not (root / ".git").exists():
            raise InitError(f"The vault at {root} has no git repository. "
                            "Run `git init` there, then run `pkm init` again.")
        hook = root / ".git" / "hooks" / "pre-push"
        if not hook.is_file() or hook.read_text() != _hook_text(root) or not os.access(hook, os.X_OK):
            _install_hook(root)
        warning = hooks_path_warning(root)
        return [warning] if warning else []
    if shutil.which("git") is None:
        raise InitError("git is not installed. Install git, then run `pkm init` again.")
    problems = check_vault(root, [])
    if problems:
        raise InitError("The vault path is not safe:\n" + "\n".join(f"- {p}" for p in problems))
    if root.exists() and (not root.is_dir() or _has_content(root)):
        raise InitError(f"{root} is not empty and is not a vault. "
                        "Choose an empty or new folder with `pkm --root`.")
    root.mkdir(parents=True, exist_ok=True)
    (root / "config.toml").write_text(_config_text(harness))
    (root / ".gitignore").write_text(data_text("vault.gitignore"))
    gold = root / "gold"
    for f in FOLDERS:
        (gold / f).mkdir(parents=True, exist_ok=True)
    (gold / "_dashboards").mkdir(exist_ok=True)
    (gold / "_dashboards" / "memory.base").write_text(data_text("memory.base"))
    write_index(gold)
    append_log(gold, now_iso()[:10], ["* **Initialization**: created the vault"])
    if _git(root, "init", "-b", "main").returncode != 0:
        _git(root, "init")
    for key, val in (("user.name", "agent-memory"), ("user.email", "agent-memory@localhost")):
        if not _git(root, "config", key).stdout.strip():
            _git(root, "config", key, val)
    _install_hook(root)
    _git(root, "add", "-A")
    c = _git(root, "commit", "-q", "-m", "docs(memory): initialise vault")
    if c.returncode != 0:
        raise InitError(f"The first commit failed: {(c.stderr or c.stdout).strip()}")
    warnings = []
    hooks_warning = hooks_path_warning(root)
    if hooks_warning:
        warnings.append(hooks_warning)
    folder = protected_folder(root)
    if folder:
        warnings.append(f"The vault is inside ~/{folder}. macOS can block scheduled runs there. "
                        "Move it to a path such as ~/.agent-memory.")
    return warnings
