import os
import shlex
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from agent_memory import init as init_mod
from agent_memory.config import load_config
from agent_memory.guard import UPSTREAM
from agent_memory.init import InitError, init_vault
from agent_memory.okf import check_bundle
from agent_memory.pkm import main
from agent_memory.presets import PRESETS

PKM_PY = f"{shlex.quote(sys.executable)} -m agent_memory.pkm"


@pytest.fixture(autouse=True)
def _pkm_via_python(monkeypatch, tmp_path_factory):
    monkeypatch.setattr(init_mod, "_pkm_cmd", lambda: PKM_PY)
    home = tmp_path_factory.mktemp("home")  # no global git identity, no real ~
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(home / "gitconfig"))
    monkeypatch.delenv("PKM_ROOT", raising=False)


def git(root, *a):
    return subprocess.run(["git", "-C", str(root), *a], capture_output=True, text=True)


def snapshot(d: Path):
    return sorted(str(p.relative_to(d)) for p in d.rglob("*"))


def test_init_createsConformantVault(tmp_path):
    root = tmp_path / "v"
    assert init_vault(root) == []
    assert check_bundle(root / "gold") == []
    log = git(root, "log", "--format=%s").stdout.split("\n")
    assert [x for x in log if x] == ["docs(memory): initialise vault"]
    hook = root / ".git" / "hooks" / "pre-push"
    assert os.access(hook, os.X_OK)
    assert shlex.quote(str(root.resolve())) in hook.read_text()
    assert hook.read_text().startswith("#!/bin/sh")
    for f in ("corrections", "preferences", "info", "projects"):
        assert (root / "gold" / f).is_dir()
    assert "* **Initialization**" in (root / "gold" / "log.md").read_text()
    assert (root / "gold" / "_dashboards" / "memory.base").is_file()
    assert git(root, "config", "user.name").stdout.strip() == "agent-memory"
    assert git(root, "remote").stdout.strip() == ""


def test_init_gitignoreTracksOnlyGoldConfigGitignore(tmp_path):
    root = tmp_path / "v"
    init_vault(root)
    for ignored in (".state/runs.jsonl", "bronze/x.parquet", "silver/a.jsonl", "curation-rubric.md"):
        assert git(root, "check-ignore", "-q", ignored).returncode == 0, ignored
    for kept in ("gold/index.md", "gold/info/n.md", "config.toml", ".gitignore"):
        assert git(root, "check-ignore", "-q", kept).returncode == 1, kept
    tracked = git(root, "ls-files").stdout.split()
    assert "config.toml" in tracked and "gold/index.md" in tracked
    assert not [t for t in tracked if t.startswith((".state", "bronze", "silver"))]


@pytest.mark.parametrize("harness", sorted(PRESETS))
def test_init_configHasPresetCommands(tmp_path, harness):
    root = tmp_path / "v"
    init_vault(root, harness)
    tomllib.loads((root / "config.toml").read_text())
    cfg = load_config(root)
    assert cfg.extract_cmd == PRESETS[harness].extract_cmd
    assert cfg.merge_cmd == PRESETS[harness].merge_cmd
    assert "Skip session files" in (root / "config.toml").read_text()  # comments kept


def test_init_keepsExistingGitIdentity(tmp_path, monkeypatch):
    (Path(os.environ["HOME"]) / "gitconfig").write_text("[user]\n\tname = Real\n\temail = r@x\n")
    root = tmp_path / "v"
    init_vault(root)
    assert git(root, "log", "--format=%an").stdout.strip() == "Real"
    assert git(root, "config", "--local", "user.name").stdout.strip() == ""


def test_init_twiceIsNoop(tmp_path):
    root = tmp_path / "v"
    init_vault(root)
    before, head = snapshot(root), git(root, "rev-parse", "HEAD").stdout
    mtime = (root / "config.toml").stat().st_mtime_ns
    assert init_vault(root) == []
    assert snapshot(root) == before
    assert git(root, "rev-parse", "HEAD").stdout == head
    assert (root / "config.toml").stat().st_mtime_ns == mtime


def test_init_twiceReinstallsMissingHook(tmp_path):
    root = tmp_path / "v"
    init_vault(root)
    hook = root / ".git" / "hooks" / "pre-push"
    hook.unlink()
    assert init_vault(root) == []
    assert os.access(hook, os.X_OK)


def test_init_existingVault_unsafeRemoteRefused(tmp_path):
    root = tmp_path / "v"
    init_vault(root)
    git(root, "remote", "add", "origin", UPSTREAM)
    with pytest.raises(InitError, match="upstream-remote"):
        init_vault(root)
    assert main(["--root", str(root), "init"]) == 1


def test_init_existingVault_staleHookRewritten(tmp_path):
    root = tmp_path / "v"
    init_vault(root)
    hook = root / ".git" / "hooks" / "pre-push"
    expected = hook.read_text()
    hook.write_text("#!/bin/sh\nexit 0\n")
    hook.chmod(0o644)
    assert init_vault(root) == []
    assert hook.read_text() == expected
    assert os.access(hook, os.X_OK)


def test_init_existingVault_noGitRepoRefused(tmp_path):
    root = tmp_path / "v"
    init_vault(root)
    import shutil
    shutil.rmtree(root / ".git")
    with pytest.raises(InitError, match="no git repository"):
        init_vault(root)


def test_hookTemplate_failsClosedComment():
    from agent_memory.resources import data_text
    assert "fail closed" in data_text("pre-push")


def test_init_refusesUnrelatedNonEmptyDir(tmp_path):
    root = tmp_path / "docs"
    root.mkdir()
    (root / "thesis.txt").write_text("keep")
    with pytest.raises(InitError, match="not empty"):
        init_vault(root)
    assert snapshot(root) == ["thesis.txt"]


def test_init_refusesInsideCheckout(tmp_path):
    co = tmp_path / "co"
    co.mkdir()
    (co / "pyproject.toml").write_text('[project]\nname = "agent-memory"\n')
    root = co / "vault"
    with pytest.raises(InitError, match="inside-checkout"):
        init_vault(root)
    assert not root.exists()


def test_init_refusesWithoutGit(tmp_path, monkeypatch):
    monkeypatch.setattr(init_mod.shutil, "which", lambda n: None)
    with pytest.raises(InitError, match="git"):
        init_vault(tmp_path / "v")
    assert not (tmp_path / "v").exists()


def test_init_unknownHarness(tmp_path):
    with pytest.raises(InitError):
        init_vault(tmp_path / "v", "nope")


def test_init_pathWithSpace_hookRuns(tmp_path):
    root = tmp_path / "My Vault"
    init_vault(root)
    hook = root / ".git" / "hooks" / "pre-push"
    ok = subprocess.run(["sh", str(hook), "origin", "https://git.example.com/a/b"],
                        capture_output=True, text=True)
    assert ok.returncode == 0, ok.stderr
    bad = subprocess.run(["sh", str(hook), "origin", UPSTREAM], capture_output=True, text=True)
    assert bad.returncode == 1
    assert "upstream-remote" in bad.stderr


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS protected folders")
def test_init_warnsProtectedFolder(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / "Documents").mkdir(parents=True)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    warnings = init_vault(home / "Documents" / "vault")
    assert len(warnings) == 1 and "Documents" in warnings[0]


def test_cli_initThenRun_usesRootFlag(tmp_path, capsys):
    root = tmp_path / "v"
    assert main(["--root", str(root), "init", "--harness", "pi"]) == 0
    assert (root / "config.toml").is_file()
    assert main(["--root", str(root), "init"]) == 0  # second call: no-op


def test_cli_initRefusal_exits1WithMessage(tmp_path, capsys):
    d = tmp_path / "d"
    d.mkdir()
    (d / "f").write_text("x")
    assert main(["--root", str(d), "init"]) == 1
    assert "not empty" in capsys.readouterr().err


def test_cli_run_returnsPipelineExitCode(tmp_path, monkeypatch):
    from agent_memory import runner
    seen = []
    monkeypatch.setattr(runner, "run_pipeline", lambda r: seen.append(r) or 7)
    assert main(["--root", str(tmp_path), "run"]) == 7
    assert seen == [tmp_path.resolve()]


def test_readBeforeInit_createsNothing_thenInitWorks(tmp_path, monkeypatch, capsys):
    default = tmp_path / "home" / ".agent-memory"
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    (tmp_path / "home").mkdir()
    assert main(["recall", "x"]) == 0
    assert main(["context"]) == 0
    assert not default.exists()
    assert main(["init"]) == 0
    assert (default / "config.toml").is_file()


def test_init_acceptsRootWithOnlyUsageLog(tmp_path):
    root = tmp_path / "v"
    (root / ".state").mkdir(parents=True)
    (root / ".state" / "usage.jsonl").write_text("{}\n")
    init_vault(root)
    assert (root / "config.toml").is_file()


def test_init_refusesStateWithOtherFiles(tmp_path):
    root = tmp_path / "v"
    (root / ".state").mkdir(parents=True)
    (root / ".state" / "usage.jsonl").write_text("{}\n")
    (root / ".state" / "other").write_text("x")
    with pytest.raises(InitError, match="not empty"):
        init_vault(root)


def test_init_hooksPathElsewhere_returnsWarning(tmp_path):
    root = tmp_path / "v"
    init_vault(root)
    git(root, "config", "core.hooksPath", "/elsewhere")
    warnings = init_vault(root)
    assert len(warnings) == 1 and "inactive" in warnings[0] and "core.hooksPath" in warnings[0]
    git(root, "config", "--unset", "core.hooksPath")
    assert init_vault(root) == []


def test_init_missingPath_noSpuriousGitError(tmp_path):
    from agent_memory.guard import check_vault
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "agent-memory"\n')
    (tmp_path / ".git").mkdir()
    problems = check_vault(tmp_path / "new", [])
    assert [p.split(":")[0] for p in problems] == ["inside-checkout"]
