import os
import plistlib
import shlex
import subprocess
from pathlib import Path

import pytest

from agent_memory import init as init_mod
from agent_memory import schedule
from agent_memory.guard import UPSTREAM
from agent_memory.init import init_vault
from agent_memory.pkm import main
from agent_memory.schedule import (LABEL, ScheduleError, install, remove, render_cron,
                                   render_launchd, render_systemd, status)


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path_factory):
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(home / "gitconfig"))
    monkeypatch.delenv("PKM_ROOT", raising=False)
    monkeypatch.setattr(init_mod, "_pkm_cmd", lambda: "/opt/my bin/pkm")
    monkeypatch.setattr(schedule.os, "getuid", lambda: 501)


class FakeRun:
    def __init__(self, fail=(), crontab="", missing=(), crontab_err=None):
        self.calls, self.fail, self.crontab, self.written = [], fail, crontab, None
        self.missing, self.crontab_err = missing, crontab_err

    def __call__(self, cmd, **kw):
        self.calls.append(cmd)
        if cmd[0] in self.missing:
            raise FileNotFoundError(cmd[0])
        if cmd[:2] == ["crontab", "-l"] and self.crontab_err:
            return subprocess.CompletedProcess(cmd, 1, "", self.crontab_err)
        if cmd[:2] == ["crontab", "-l"]:
            if not self.crontab:
                return subprocess.CompletedProcess(cmd, 1, "", "no crontab for x")
            return subprocess.CompletedProcess(cmd, 0, self.crontab, "")
        if cmd[:2] == ["crontab", "-"]:
            self.written = self.crontab = kw["input"]
        rc = 1 if any(f in cmd for f in self.fail) else 0
        return subprocess.CompletedProcess(cmd, rc, "", "")


@pytest.fixture
def vault(tmp_path):
    root = tmp_path / "my vault"
    init_vault(root)
    return root


def test_launchd_roundtripWithSpace(tmp_path):
    root = tmp_path / "a b"
    d = plistlib.loads(render_launchd("/opt/my bin/pkm", root, (7, 30)))
    assert d["Label"] == LABEL
    assert d["ProgramArguments"] == ["/opt/my bin/pkm", "--root", str(root), "run"]
    assert d["StartCalendarInterval"] == {"Hour": 7, "Minute": 30}
    assert d["StandardOutPath"] == str(root / ".state/logs/launchd.log")
    assert d["RunAtLoad"] is False and "PATH" in d["EnvironmentVariables"]


def test_systemd_quotesPaths(tmp_path):
    root = tmp_path / "a b"
    svc, timer = render_systemd("/opt/my bin/pkm", root, (7, 5))
    assert "Type=oneshot" in svc
    line = [x for x in svc.splitlines() if x.startswith("ExecStart=")][0]
    assert line == f'ExecStart="/opt/my bin/pkm" "--root" "{root}" "run"'
    assert "OnCalendar=*-*-* 07:05:00" in timer
    assert "Persistent=true" in timer and "WantedBy=timers.target" in timer


def test_cron_quotesPaths(tmp_path):
    root = tmp_path / "a b"
    line = render_cron("/opt/my bin/pkm", root, (7, 30))
    assert "\n" not in line.strip() and line.endswith("# agent-memory")
    assert line.startswith("30 7 * * * ")
    body = line[len("30 7 * * * "):-len(" # agent-memory")]
    toks = shlex.split(body)
    assert toks[:4] == ["/opt/my bin/pkm", "--root", str(root), "run"]
    assert toks[4:] == [">>", str(root / ".state/logs/cron.log"), "2>&1"]


def test_installDarwin(vault, tmp_path):
    home, run = tmp_path / "h", FakeRun()
    msg = install(vault, run=run, home=home, platform="darwin")
    plist = home / "Library/LaunchAgents" / f"{LABEL}.plist"
    assert plist.is_file()
    assert ["launchctl", "bootstrap", "gui/501", str(plist)] in run.calls
    assert ["launchctl", "bootout", f"gui/501/{LABEL}"] in run.calls
    assert "07:30" in msg and "launchd.log" in msg
    assert (vault / ".state/logs").is_dir()


def test_installDarwin_bootoutFailureIgnored_bootstrapFailureRaises(vault, tmp_path):
    install(vault, run=FakeRun(fail=("bootout",)), home=tmp_path / "h", platform="darwin")
    with pytest.raises(ScheduleError):
        install(vault, run=FakeRun(fail=("bootstrap",)), home=tmp_path / "h", platform="darwin")


def test_removeDarwin(vault, tmp_path):
    home, run = tmp_path / "h", FakeRun()
    install(vault, run=run, home=home, platform="darwin")
    plist = home / "Library/LaunchAgents" / f"{LABEL}.plist"
    assert "installed" in status(run=run, home=home, platform="darwin")
    remove(run=run, home=home, platform="darwin")
    assert not plist.exists()
    assert "not installed" in status(run=run, home=home, platform="darwin")


def test_installSystemd(vault, tmp_path):
    home, run = tmp_path / "h", FakeRun()
    msg = install(vault, at="22:15", run=run, home=home, platform="linux")
    assert "enable-linger" in msg
    d = home / ".config/systemd/user"
    assert (d / "agent-memory.service").is_file() and "22:15" in (d / "agent-memory.timer").read_text()
    assert ["systemctl", "--user", "enable", "--now", "agent-memory.timer"] in run.calls
    assert ["systemctl", "--user", "daemon-reload"] in run.calls
    remove(run=run, home=home, platform="linux")
    assert not (d / "agent-memory.service").exists() and not (d / "agent-memory.timer").exists()
    assert ["systemctl", "--user", "disable", "--now", "agent-memory.timer"] in run.calls


def test_cronIdempotent_keepsOthers(vault, tmp_path):
    run = FakeRun(fail=("show-environment",), crontab="0 1 * * * other\n")
    install(vault, run=run, home=tmp_path / "h", platform="linux")
    install(vault, at="08:00", run=run, home=tmp_path / "h", platform="linux")
    lines = run.crontab.splitlines()
    assert lines[0] == "0 1 * * * other"
    assert sum("# agent-memory" in x for x in lines) == 1
    assert "0 8 * * *" in run.crontab
    assert "installed (cron), daily at 08:00" in status(run=run, home=tmp_path / "h", platform="linux")
    remove(run=run, home=tmp_path / "h", platform="linux")
    assert run.crontab.strip() == "0 1 * * * other"


@pytest.mark.parametrize("at", ["25:00", "7:5", "abc", "12:60"])
def test_badTime_rejected(vault, tmp_path, at):
    run = FakeRun()
    with pytest.raises(ScheduleError):
        install(vault, at=at, run=run, home=tmp_path / "h", platform="darwin")
    assert run.calls == []


def test_cliBadTime_exit1(vault, capsys):
    assert main(["--root", str(vault), "schedule", "install", "--at", "25:00"]) == 1
    assert capsys.readouterr().err


def test_nonVault_refusedWritesNothing(tmp_path):
    home, run = tmp_path / "h", FakeRun()
    with pytest.raises(ScheduleError):
        install(tmp_path / "nope", run=run, home=home, platform="darwin")
    assert not home.exists() and run.calls == [] and not (tmp_path / "nope").exists()


def test_upstreamRemote_refused(vault, tmp_path):
    subprocess.run(["git", "-C", str(vault), "remote", "add", "origin", UPSTREAM], check=True)
    home, run = tmp_path / "h", FakeRun()
    with pytest.raises(ScheduleError):
        install(vault, run=run, home=home, platform="darwin")
    assert not home.exists() and run.calls == []


def test_unsupportedPlatform(vault, tmp_path):
    with pytest.raises(ScheduleError, match="Not supported on this system."):
        install(vault, run=FakeRun(), home=tmp_path / "h", platform="win32")


def test_systemctlMissing_fallsBackToCron(vault, tmp_path):
    run = FakeRun(missing=("systemctl",))
    msg = install(vault, run=run, home=tmp_path / "h", platform="linux")
    assert "cron" in msg and "# agent-memory" in run.crontab


def test_crontabMissing_raisesWritesNothing(vault, tmp_path):
    run = FakeRun(missing=("systemctl", "crontab"))
    with pytest.raises(ScheduleError, match="crontab not found"):
        install(vault, run=run, home=tmp_path / "h", platform="linux")
    assert run.written is None and ["crontab", "-"] not in run.calls


def test_launchctlMissing_raises(vault, tmp_path):
    with pytest.raises(ScheduleError, match="launchctl not found"):
        install(vault, run=FakeRun(missing=("launchctl",)), home=tmp_path / "h", platform="darwin")


def test_cliMissingBinary_exit1(vault, capsys, monkeypatch):
    def boom(cmd, **kw):
        raise FileNotFoundError(cmd[0])
    monkeypatch.setattr(schedule.install, "__defaults__", ("07:30", boom))  # default run=
    monkeypatch.setattr(schedule.sys, "platform", "darwin")
    assert main(["--root", str(vault), "schedule", "install"]) == 1
    assert "launchctl not found" in capsys.readouterr().err


def test_cronReadFailure_neverWrites(vault, tmp_path):
    run = FakeRun(fail=("show-environment",), crontab_err="permission denied")
    with pytest.raises(ScheduleError):
        install(vault, run=run, home=tmp_path / "h", platform="linux")
    assert not any(c[:2] == ["crontab", "-"] for c in run.calls)


def test_removeCron_noCrontab_skipsWrite(tmp_path):
    run = FakeRun(fail=("show-environment",))
    remove(run=run, home=tmp_path / "h", platform="linux")
    assert not any(c[:2] == ["crontab", "-"] for c in run.calls)


def test_quotingSpecialChars(tmp_path):
    root = tmp_path / "it's \"q\" 50% $HOME"
    pkm = "/opt/p'k\"m/pkm"
    svc, _ = render_systemd(pkm, root, (7, 30))
    line = [x for x in svc.splitlines() if x.startswith("ExecStart=")][0]
    sd_root = str(root).replace('"', '\\"').replace("%", "%%").replace("$", "$$")
    assert line == f'ExecStart="/opt/p\'k\\"m/pkm" "--root" "{sd_root}" "run"'
    cron = render_cron(pkm, root, (7, 30))
    assert "\\%" in cron and "50%" not in cron.replace("\\%", "")
    cmd = cron[len("30 7 * * * "):-len(" # agent-memory")].replace("\\%", "%")
    assert shlex.split(cmd)[:4] == [pkm, "--root", str(root), "run"]


def test_pathCaptured(monkeypatch, tmp_path):
    monkeypatch.setenv("PATH", "/x/bin:/y/bin")
    d = plistlib.loads(render_launchd("/p", tmp_path, (1, 2)))
    assert d["EnvironmentVariables"]["PATH"] == os.environ["PATH"] == "/x/bin:/y/bin"


def test_arabicIndicDigits_rejected(vault, tmp_path):
    with pytest.raises(ScheduleError):
        install(vault, at="٠٧:٣٠", run=FakeRun(), home=tmp_path / "h", platform="darwin")
