import json
import os
import shlex
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

import pytest

from agent_memory import doctor as doctor_mod
from agent_memory import init as init_mod
from agent_memory.guard import UPSTREAM
from agent_memory.init import init_vault
from agent_memory.pkm import main

PKM_PY = f"{shlex.quote(sys.executable)} -m agent_memory.pkm"


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path_factory):
    monkeypatch.setattr(init_mod, "_pkm_cmd", lambda: PKM_PY)
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(home / "gitconfig"))
    monkeypatch.delenv("PKM_ROOT", raising=False)
    monkeypatch.setattr(doctor_mod, "_default_run", _fake_run)
    monkeypatch.setattr(doctor_mod, "_default_home", lambda: home)
    monkeypatch.setattr(doctor_mod, "_default_which", _which)


def _fake_run(*a, **k):
    return subprocess.CompletedProcess(a, 1, "", "")


def _which(name):
    return f"/usr/bin/{name}"


@pytest.fixture
def vault(tmp_path):
    root = tmp_path / "v"
    init_vault(root)
    return root


def by_name(checks):
    return {c.name: c for c in checks}


def run(root, **kw):
    kw.setdefault("run", _fake_run)
    kw.setdefault("home", root.parent / "h")
    kw.setdefault("platform", "linux")
    kw.setdefault("which", _which)
    return doctor_mod.run_checks(root, **kw)


def hook(root):
    return root / ".git" / "hooks" / "pre-push"


def runs_row(root, status, ts):
    p = root / ".state" / "runs.jsonl"
    p.parent.mkdir(exist_ok=True)
    row = {"ts": ts, "stage": "daily", "harness": "all", "status": status,
           "sessions": 0, "messages": 0, "error": None}
    p.write_text(json.dumps(row) + "\n")


def iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def test_healthy_allErrorChecksOk(vault):
    checks = run(vault)
    assert [c for c in checks if c.level == "error" and not c.ok] == []
    assert len(checks) == 10


def test_upstreamRemote_guardFails_exit1(vault, capsys):
    subprocess.run(["git", "-C", str(vault), "remote", "add", "origin", UPSTREAM], check=True)
    guard = [c for c in run(vault) if c.name == "guard"][0]
    assert not guard.ok and guard.level == "error"
    assert main(["--root", str(vault), "doctor"]) == 1
    assert "FAIL guard" in capsys.readouterr().out


def test_missingHook_fails(vault):
    hook(vault).unlink()
    c = [x for x in run(vault) if x.name == "pre-push hook"][0]
    assert not c.ok and c.level == "error"


def test_changedHook_warnsOnly(vault):
    hook(vault).write_text(hook(vault).read_text() + "\n# edited\n")
    c = [x for x in run(vault) if x.name == "pre-push hook"][0]
    assert not c.ok and c.level == "warn"


def test_missingMergeBinary_fails(vault):
    c = [x for x in run(vault, which=lambda n: None if n == "claude" else f"/x/{n}")
         if x.name == "binaries"][0]
    assert not c.ok and c.level == "error" and "claude" in c.detail


def test_nonOkfNote_failsWithPath(vault):
    (vault / "gold" / "info" / "bad.md").write_text("no front matter\n")
    c = [x for x in run(vault) if x.name == "OKF conformance"][0]
    assert not c.ok and "bad.md" in c.detail


def test_failedLastRun_warns(vault):
    runs_row(vault, "error", iso(datetime.now(timezone.utc)))
    c = [x for x in run(vault) if x.name == "last run"][0]
    assert not c.ok and c.level == "warn"


def test_staleLastRun_warns(vault):
    runs_row(vault, "ok", iso(datetime.now(timezone.utc) - timedelta(hours=60)))
    c = [x for x in run(vault) if x.name == "last run"][0]
    assert not c.ok and c.level == "warn"


def test_recentOkRun_passes(vault):
    runs_row(vault, "ok", iso(datetime.now(timezone.utc) - timedelta(hours=1)))
    assert [x for x in run(vault) if x.name == "last run"][0].ok


def test_noRuns_warns(vault):
    c = [x for x in run(vault) if x.name == "last run"][0]
    assert not c.ok and c.level == "warn" and "no runs yet" in c.detail


def test_mergeCmdWithoutEdits_warns(vault):
    cfg = vault / "config.toml"
    cfg.write_text(cfg.read_text().replace(
        "--permission-mode acceptEdits", "").replace('claude -p --model sonnet', 'mytool -p'))
    c = [x for x in run(vault) if x.name == "merge permissions"][0]
    assert not c.ok and c.level == "warn" and "gold/" in c.detail


def test_checkThatRaises_isReported(vault, monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("kaboom")
    monkeypatch.setattr(doctor_mod, "check_bundle", boom)
    c = [x for x in run(vault) if x.name == "OKF conformance"][0]
    assert not c.ok and "kaboom" in c.detail


def test_json_output(vault, capsys):
    main(["--root", str(vault), "doctor", "--json"])
    data = json.loads(capsys.readouterr().out)
    assert isinstance(data, list) and data
    assert all(set(d) == {"name", "ok", "detail", "level"} for d in data)


def test_nonVault_exit1_noTraceback(tmp_path, capsys):
    assert main(["--root", str(tmp_path / "nope"), "doctor"]) == 1
    cap = capsys.readouterr()
    assert "pkm init" in cap.out and "Traceback" not in cap.out + cap.err


def test_hookClaude_json(capsys):
    assert main(["hook", "claude"]) == 0
    out = capsys.readouterr().out
    assert "Bash(pkm recall:*)" in out
    assert "SessionStart" in out and '"hooks"' in out


def test_instructions(capsys):
    assert main(["instructions"]) == 0
    assert "pkm recall" in capsys.readouterr().out


def test_hookAndInstructions_noVault_emptyHome(tmp_path):
    home = tmp_path / "emptyhome"
    home.mkdir()
    env = {**os.environ, "HOME": str(home), "PKM_ROOT": str(tmp_path / "none")}
    for args in (["hook", "codex"], ["instructions"]):
        r = subprocess.run([sys.executable, "-m", "agent_memory.pkm", *args],
                           env=env, capture_output=True, text=True)
        assert r.returncode == 0 and r.stdout.strip()
    assert list(home.iterdir()) == []
