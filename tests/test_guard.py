import subprocess
import sys
from pathlib import Path

import pytest

from agent_memory.guard import (UPSTREAM, check_push_url, check_vault,
                                normalise_remote, protected_folder)
from agent_memory.pkm import main

NORM = "github.com/danielcauser/agent-memory"


def _codes(msgs):
    return {m.split(":", 1)[0] for m in msgs}


def _pyproject(d: Path, name="agent-memory"):
    d.mkdir(parents=True, exist_ok=True)
    (d / "pyproject.toml").write_text(f'[project]\nname = "{name}"\n')


def _git_remote(d: Path, url: str):
    d.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(d)], check=True)
    subprocess.run(["git", "-C", str(d), "remote", "add", "origin", url], check=True)


def test_normaliseRemote_variants():
    for u in ("git@github.com:DanielCauser/agent-memory.git",
              "https://GitHub.com/DanielCauser/agent-memory/",
              "ssh://git@github.com/DanielCauser/agent-memory"):
        assert normalise_remote(u) == NORM


def test_checkVault_insideCheckout(tmp_path):
    _pyproject(tmp_path / "co")
    v = tmp_path / "co" / "vault"
    v.mkdir()
    assert "inside-checkout" in _codes(check_vault(v, []))


def test_checkVault_otherProjectOk(tmp_path):
    _pyproject(tmp_path / "co", name="other")
    (tmp_path / "co" / "pyproject.toml").write_text("not [valid toml")
    v = tmp_path / "co" / "vault"
    v.mkdir()
    assert check_vault(v, []) == []


def test_checkVault_insidePackage(tmp_path):
    v = tmp_path / "pkg" / "v"
    v.mkdir(parents=True)
    assert "inside-package" in _codes(check_vault(v, [], package_dir=tmp_path / "pkg"))


def test_checkVault_upstreamRemote(tmp_path):
    url = "git@github.com:DanielCauser/agent-memory.git"
    _git_remote(tmp_path / "v", url)
    assert "upstream-remote" in _codes(check_vault(tmp_path / "v", [url]))


def test_checkVault_publicRemoteNeedsOptIn(tmp_path):
    _git_remote(tmp_path / "v", "https://github.com/me/vault.git")
    assert "public-remote" in _codes(check_vault(tmp_path / "v", []))
    assert check_vault(tmp_path / "v", ["git@github.com:me/vault.git"]) == []


def test_checkVault_privateHostOk(tmp_path):
    _git_remote(tmp_path / "v", "https://git.example.com/me/vault.git")
    assert check_vault(tmp_path / "v", []) == []


def test_checkVault_noGitRepoOk(tmp_path):
    (tmp_path / "v").mkdir()
    assert check_vault(tmp_path / "v", []) == []


def test_checkVault_followsSymlink(tmp_path):
    _pyproject(tmp_path / "co")
    (tmp_path / "co" / "vault").mkdir()
    link = tmp_path / "link"
    link.symlink_to(tmp_path / "co" / "vault")
    assert "inside-checkout" in _codes(check_vault(link, []))


def test_checkVault_legacyVaultMessage(tmp_path):
    v = tmp_path / "v"
    _pyproject(v)
    (v / "tools").mkdir()
    msgs = check_vault(v, [])
    assert "inside-checkout" in _codes(msgs)
    assert any("remove the code files" in m for m in msgs)


def test_checkPushUrl():
    assert "upstream-remote" in _codes(check_push_url(UPSTREAM, [UPSTREAM]))
    assert "public-remote" in _codes(check_push_url("git@gitlab.com:a/b.git", []))
    assert check_push_url("git@gitlab.com:a/b.git", ["https://gitlab.com/a/b"]) == []
    assert check_push_url("weird", []) == []


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS only")
def test_protectedFolder_documents(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    assert protected_folder(tmp_path / "Documents" / "v") == "Documents"
    assert protected_folder(tmp_path / "elsewhere") is None


def test_cli_prePush_blocksUpstream(tmp_path, capsys):
    v = tmp_path / "v"
    v.mkdir()
    assert main(["--root", str(v), "guard", "--pre-push", "origin", UPSTREAM]) == 1
    assert "upstream-remote" in capsys.readouterr().err


def test_cli_guard_safeVault(tmp_path):
    assert main(["--root", str(tmp_path), "guard"]) == 0
