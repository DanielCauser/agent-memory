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


def _split(url: str) -> tuple[str, str]:
    """Return (host, path) for URL-style and scp-style remotes. Split userinfo on the LAST '@'."""
    u = url.strip()
    m = re.match(r"^[a-z][a-z0-9+.-]*://([^/]*)/?(.*)$", u, re.I)
    if m:
        auth, path = m.group(1), m.group(2)
        host = auth.rpartition("@")[2]
        host = re.sub(r":\d*$", "", host)
    else:
        m = re.match(r"^([^/]*?):(.*)$", u)
        if not m:
            return "", u
        host, path = m.group(1).rpartition("@")[2], m.group(2)
    return host, path


def _canon_host(host: str) -> str:
    h = host.lower().rstrip(".")
    for prefix in ("www.", "ssh."):
        h = h.removeprefix(prefix)
    return h


def normalise_remote(url: str) -> str:
    """Return '<host>/<owner>/<repo>', lowercased, for https, ssh:// and scp-style URLs."""
    host, path = _split(url)
    path = path.strip().lower().strip("/")
    while path.endswith(".git"):
        path = path.removesuffix(".git").rstrip("/")
    return f"{_canon_host(host)}/{path}" if host else path


def _redact(url: str) -> str:
    return re.sub(r"^([a-z][a-z0-9+.-]*://)[^/]*@", r"\1", url.strip(), flags=re.I)


def _is_public(norm: str) -> bool:
    host = norm.split("/", 1)[0]
    return any(host == h or host.endswith("." + h) for h in PUBLIC_HOSTS)


def check_push_url(url: str, allowed_remotes: list[str]) -> list[str]:
    norm = normalise_remote(url)
    shown = _redact(url)
    if norm == normalise_remote(UPSTREAM):
        return [f"upstream-remote: {shown} is the agent-memory code repo. Never push a vault there."]
    if _is_public(norm) and norm not in {normalise_remote(a) for a in allowed_remotes}:
        return [f"public-remote: {shown} is on a public host. "
                "Use a private remote, or add it to allowed_remotes in config.toml."]
    return []


def _in_git_repo(root: Path) -> bool:
    return any((d / ".git").exists() for d in (root, *root.parents))


def _remotes(root: Path) -> list[str] | None:
    """Return remote URLs, or None if git failed."""
    try:
        out = subprocess.run(["git", "-C", str(root), "remote", "-v"], capture_output=True,
                             text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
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
    name = project.get("name") if isinstance(project, dict) else None
    return isinstance(name, str) and re.sub(r"[-_.]+", "-", name).lower() == PROJECT_NAME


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
    if real.exists() and _in_git_repo(real):
        remotes = _remotes(real)
        if remotes is None:
            problems.append("git-error: cannot read git remotes. Fix git, then run the guard again.")
        else:
            for url in remotes:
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
