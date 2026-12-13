"""Vault guard: keep a vault out of this repo and off public or upstream remotes."""
from __future__ import annotations

import re
import subprocess
import sys
import tomllib
from pathlib import Path

UPSTREAM = "https://github.com/DanielCauser/agent-memory"
PUBLIC_HOSTS = frozenset({"github.com", "gitlab.com", "bitbucket.org", "codeberg.org"})
PROJECT_NAME = "agent-memory"
_PROTECTED = ("Documents", "Desktop", "Downloads", "Library/Mobile Documents")


def normalise_remote(url: str) -> str:
    """Return '<host>/<owner>/<repo>', lowercased, for https, ssh:// and scp-style URLs."""
    u = url.strip()
    m = re.match(r"^[a-z][a-z0-9+.-]*://(?:[^@/]*@)?([^/:]+)(?::\d+)?/(.*)$", u, re.I)
    if m:
        host, path = m.group(1), m.group(2)
    else:
        m = re.match(r"^(?:[^@/\s]+@)?([^:/\s]+):(.*)$", u)
        if not m:
            return u.lower().rstrip("/").removesuffix(".git")
        host, path = m.group(1), m.group(2)
    path = path.strip("/").removesuffix(".git").rstrip("/")
    return f"{host}/{path}".lower()


def _host(norm: str) -> str:
    return norm.split("/", 1)[0]


def check_push_url(url: str, allowed_remotes: list[str]) -> list[str]:
    norm = normalise_remote(url)
    if norm == normalise_remote(UPSTREAM):
        return [f"upstream-remote: {url} is the agent-memory code repo. Never push a vault there."]
    if _host(norm) in PUBLIC_HOSTS and norm not in {normalise_remote(a) for a in allowed_remotes}:
        return [f"public-remote: {url} is on a public host. "
                "Use a private remote, or add it to allowed_remotes in config.toml."]
    return []


def _remotes(root: Path) -> list[str]:
    try:
        out = subprocess.run(["git", "-C", str(root), "remote", "-v"], capture_output=True,
                             text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return []
    if out.returncode != 0:
        return []
    urls = []
    for line in out.stdout.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1] not in urls:
            urls.append(parts[1])
    return urls


def _is_checkout(d: Path) -> bool:
    try:
        data = tomllib.loads((d / "pyproject.toml").read_text())
    except (OSError, ValueError, UnicodeDecodeError):
        return False
    project = data.get("project")
    return isinstance(project, dict) and project.get("name") == PROJECT_NAME


def check_vault(root: Path, allowed_remotes: list[str], package_dir: Path | None = None) -> list[str]:
    """Return problem messages for a vault. An empty list means safe."""
    try:
        real = Path(root).resolve()
    except (OSError, RuntimeError):
        return [f"inside-checkout: cannot resolve {root}. Choose another vault path."]
    if package_dir is None:
        import agent_memory
        package_dir = Path(agent_memory.__file__).parent
    problems: list[str] = []
    try:
        pkg = Path(package_dir).resolve()
        if real == pkg or pkg in real.parents:
            problems.append(f"inside-package: {real} is inside the agent_memory package. "
                            "Move the vault outside the code.")
    except (OSError, RuntimeError):
        pass
    for d in (real, *real.parents):
        if _is_checkout(d):
            if d == real:
                problems.append(f"inside-checkout: {real} holds the agent-memory code. "
                                "Move your data to a new vault and remove the code files here.")
            else:
                problems.append(f"inside-checkout: {real} is inside the agent-memory checkout at {d}. "
                                "Move the vault outside the repo.")
            break
    for url in _remotes(real):
        problems.extend(check_push_url(url, allowed_remotes))
    return problems


def protected_folder(root: Path) -> str | None:
    """On macOS, return the protected folder that holds root, else None."""
    if sys.platform != "darwin":
        return None
    try:
        real = Path(root).resolve()
        home = Path.home().resolve()
    except (OSError, RuntimeError):
        return None
    for name in _PROTECTED:
        base = home / name
        if real == base or base in real.parents:
            return name
    return None
