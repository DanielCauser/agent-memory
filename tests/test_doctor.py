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


def _set_merge(vault, cmd):
    cfg = vault / "config.toml"
    lines = cfg.read_text().splitlines()
    out, table = [], ""
    for ln in lines:
        if ln.startswith("["):
            table = ln.strip("[]")
        if ln.startswith("cmd = ") and table == "merge":
            ln = "cmd = " + json.dumps(cmd)
        out.append(ln)
    cfg.write_text("\n".join(out) + "\n")


def _perm(vault):
    return [x for x in run(vault) if x.name == "merge permissions"][0]


@pytest.mark.parametrize("cmd,ok", [
    ("claude -p --model sonnet", True),
    ("claude -p --permission-mode acceptEdits", True),
    ("claude -p --permission-mode bypassPermissions", False),
    ("claude -p --permission-mode=bypassPermissions", False),
    ("claude -p --dangerously-skip-permissions", False),
])
def test_claudeMergePermissions(vault, cmd, ok):
    _set_merge(vault, cmd)
    c = _perm(vault)
    assert c.ok is ok
    if not ok:
        assert c.level == "error"


def test_mergePermissionDetailsAgree(vault):
    ok = _perm(vault)
    _set_merge(vault, "pi -p")
    bad = _perm(vault)
    assert "gold/" in ok.detail and "gold/" in bad.detail
    assert not bad.ok and bad.level == "warn" and "pi" in bad.detail


def test_scheduleLaunchdNotLoaded_warns(vault, tmp_path):
    from agent_memory import schedule
    h = tmp_path / "h"
    schedule_dir = h / "Library" / "LaunchAgents"
    schedule_dir.mkdir(parents=True)
    import plistlib
    (schedule_dir / f"{schedule.LABEL}.plist").write_bytes(
        plistlib.dumps({"StartCalendarInterval": {"Hour": 7, "Minute": 30}}))
    c = [x for x in run(vault, home=h, platform="darwin") if x.name == "schedule"][0]
    assert not c.ok and c.level == "warn" and "pkm schedule install" in c.detail


def test_scheduleSystemdNotEnabled_warns(vault, tmp_path):
    from agent_memory import schedule
    h = tmp_path / "h"
    d = h / ".config" / "systemd" / "user"
    d.mkdir(parents=True)
    (d / f"{schedule.UNIT}.timer").write_text("OnCalendar=*-*-* 07:30\n")

    def fake(cmd, *a, **k):
        rc = 0 if "show-environment" in cmd else 1
        return subprocess.CompletedProcess(cmd, rc, "", "")
    c = [x for x in run(vault, home=h, platform="linux", run=fake) if x.name == "schedule"][0]
    assert not c.ok and c.level == "warn" and "pkm schedule install" in c.detail


@pytest.mark.parametrize("content", ["garbage\n", '{"status": "ok"}\n', '"str"\n',
                                     '{"ts": "yesterday", "status": "ok"}\n'])
def test_lastRunMalformed_warns(vault, content):
    (vault / ".state").mkdir(exist_ok=True)
    (vault / ".state" / "runs.jsonl").write_text(content)
    c = [x for x in run(vault) if x.name == "last run"][0]
    assert not c.ok and c.level == "warn" and "malformed" in c.detail


def test_lastRunEmptyFile_noRuns(vault):
    (vault / ".state").mkdir(exist_ok=True)
    (vault / ".state" / "runs.jsonl").write_text("")
    assert "no runs yet" in [x for x in run(vault) if x.name == "last run"][0].detail


def test_lastRunPartialTrailingLine_usesLastComplete(vault):
    runs_row(vault, "ok", iso(datetime.now(timezone.utc)))
    p = vault / ".state" / "runs.jsonl"
    p.write_text(p.read_text() + '{"ts": "20')
    assert [x for x in run(vault) if x.name == "last run"][0].ok


def test_run_checks_resolvesSymlinkedRoot(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    link = tmp_path / "link"
    link.symlink_to(real)
    init_vault(link / "v")
    c = [x for x in run(link / "v") if x.name == "pre-push hook"][0]
    assert c.ok


def test_hooksPathElsewhere_warns(vault):
    subprocess.run(["git", "-C", str(vault), "config", "core.hooksPath", "/elsewhere"], check=True)
    c = [x for x in run(vault) if x.name == "pre-push hook"][0]
    assert not c.ok and c.level == "warn" and "inactive" in c.detail and "core.hooksPath" in c.detail
    subprocess.run(["git", "-C", str(vault), "config", "--unset", "core.hooksPath"], check=True)
    assert [x for x in run(vault) if x.name == "pre-push hook"][0].ok


def test_hooksPathOwnHooksDir_ok(vault):
    subprocess.run(["git", "-C", str(vault), "config", "core.hooksPath", ".git/hooks"], check=True)
    assert [x for x in run(vault) if x.name == "pre-push hook"][0].ok


def test_hook_differentPkmPath_ok(vault):
    h = hook(vault)
    h.write_text(h.read_text().replace(PKM_PY, "/other/bin/pkm"))
    assert "/other/bin/pkm" in h.read_text()
    assert [x for x in run(vault) if x.name == "pre-push hook"][0].ok


def test_hook_differentRoot_warns(vault):
    h = hook(vault)
    h.write_text(h.read_text().replace(f"--root {shlex.quote(str(vault.resolve()))}", "--root /other"))
    c = [x for x in run(vault) if x.name == "pre-push hook"][0]
    assert not c.ok and c.level == "warn"


def test_instructions_explainSearchReadPage(capsys):
    assert main(["instructions"]) == 0
    out = capsys.readouterr().out
    assert "pkm show <path>" in out and "before you act on a memory" in out.lower()
    assert "next:" in out and "Don't browse the vault directly" in out
