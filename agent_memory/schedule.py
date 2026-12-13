"""`pkm schedule`: run `pkm run` once a day via launchd (macOS), systemd user timer or cron (Linux)."""
from __future__ import annotations

import os
import plistlib
import re
import shlex
import subprocess
import sys
from pathlib import Path

LABEL = "io.github.danielcauser.agent-memory"
TAG = "# agent-memory"
UNIT = "agent-memory"


class ScheduleError(Exception):
    """The schedule cannot change. The message says why and what to do."""


def _argv(pkm, root: Path) -> list[str]:
    head = [pkm] if isinstance(pkm, str) else list(pkm)
    return [*head, "--root", str(root), "run"]


def _log(root: Path, name: str) -> Path:
    return root / ".state" / "logs" / name


def parse_at(at: str) -> tuple[int, int]:
    m = re.fullmatch(r"([0-9]{2}):([0-9]{2})", at)
    if not m or int(m[1]) > 23 or int(m[2]) > 59:
        raise ScheduleError(f"Bad time '{at}'. Use HH:MM from 00:00 to 23:59, for example 07:30.")
    return int(m[1]), int(m[2])


def render_launchd(pkm, root: Path, at: tuple[int, int]) -> bytes:
    log = str(_log(root, "launchd.log"))
    return plistlib.dumps({
        "Label": LABEL,
        "ProgramArguments": _argv(pkm, root),
        "StartCalendarInterval": {"Hour": at[0], "Minute": at[1]},
        "StandardOutPath": log,
        "StandardErrorPath": log,
        "EnvironmentVariables": {"PATH": os.environ.get("PATH", "/usr/bin:/bin")},
        "RunAtLoad": False,
    })


def _sd_quote(arg: str) -> str:
    esc = arg.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$")
    return f'"{esc}"'


def render_systemd(pkm, root: Path, at: tuple[int, int]) -> tuple[str, str]:
    exec_start = " ".join(_sd_quote(a) for a in _argv(pkm, root))
    service = (f"[Unit]\nDescription=agent-memory daily pipeline\n\n"
               f"[Service]\nType=oneshot\nExecStart={exec_start}\n")
    timer = (f"[Unit]\nDescription=agent-memory daily timer\n\n"
             f"[Timer]\nOnCalendar=*-*-* {at[0]:02d}:{at[1]:02d}:00\nPersistent=true\n\n"
             f"[Install]\nWantedBy=timers.target\n")
    return service, timer


def render_cron(pkm, root: Path, at: tuple[int, int]) -> str:
    cmd = " ".join(shlex.quote(a) for a in _argv(pkm, root))
    log = shlex.quote(str(_log(root, "cron.log")))
    line = f"{at[1]} {at[0]} * * * {cmd} >> {log} 2>&1 {TAG}"
    return line.replace("%", "\\%")  # cron treats a bare % as a newline


def _backend(platform: str, run) -> str:
    if platform == "darwin":
        return "launchd"
    if platform.startswith("linux"):
        ok = _sh(run, "systemctl", "--user", "show-environment")
        return "systemd" if ok.returncode == 0 else "cron"
    raise ScheduleError("Not supported on this system.")


def _check_vault(root: Path) -> None:
    from agent_memory.runner import _check_root
    problems = _check_root(root)
    if problems:
        raise ScheduleError("Not scheduled. " + " ".join(problems))


def _sh(run, *cmd: str, **kw) -> subprocess.CompletedProcess:
    try:
        return run(list(cmd), capture_output=True, text=True, **kw)
    except OSError:  # binary missing or not runnable
        return subprocess.CompletedProcess(list(cmd), 127, "", f"{cmd[0]} not found")


def _need(r: subprocess.CompletedProcess, name: str, hint: str) -> None:
    if r.returncode == 127 and "not found" in (r.stderr or ""):
        raise ScheduleError(f"{name} not found. {hint}")


def _crontab(run) -> tuple[list[str], bool]:
    """Return (lines without our tag, whether our tagged line was present)."""
    r = _sh(run, "crontab", "-l")
    _need(r, "crontab", "Install cron or use systemd.")
    if r.returncode != 0:
        if (r.stderr or "").strip().startswith("no crontab for"):
            return [], False
        raise ScheduleError(f"Cannot read the crontab: {(r.stderr or '').strip()}")
    lines = r.stdout.splitlines()
    kept = [x for x in lines if not x.rstrip().endswith(TAG)]
    return kept, len(kept) != len(lines)


def _write_crontab(run, lines: list[str]) -> None:
    r = _sh(run, "crontab", "-", input="".join(x + "\n" for x in lines))
    _need(r, "crontab", "Install cron or use systemd.")
    if r.returncode != 0:
        raise ScheduleError(f"Cannot write the crontab: {(r.stderr or '').strip()}")


def install(root: Path, at: str = "07:30", run=subprocess.run, *,
            home: Path | None = None, platform: str | None = None) -> str:
    hm, plat = Path(home) if home else Path.home(), platform or sys.platform
    when = parse_at(at)
    backend = _backend(plat, run)
    root = Path(root).expanduser().resolve()
    _check_vault(root)
    from agent_memory import init as init_mod
    pkm = shlex.split(init_mod._pkm_cmd())
    (root / ".state" / "logs").mkdir(parents=True, exist_ok=True)
    hhmm = f"{when[0]:02d}:{when[1]:02d}"
    if backend == "launchd":
        plist = hm / "Library" / "LaunchAgents" / f"{LABEL}.plist"
        target = f"gui/{os.getuid()}"
        _need(_sh(run, "launchctl", "bootout", f"{target}/{LABEL}"), "launchctl", "Use macOS.")
        plist.parent.mkdir(parents=True, exist_ok=True)
        plist.write_bytes(render_launchd(pkm, root, when))
        r = _sh(run, "launchctl", "bootstrap", target, str(plist))
        if r.returncode != 0:
            raise ScheduleError(f"launchctl bootstrap failed: {(r.stderr or '').strip()}")
        return f"Scheduled daily at {hhmm} with launchd. Log: {_log(root, 'launchd.log')}"
    if backend == "systemd":
        d = hm / ".config" / "systemd" / "user"
        d.mkdir(parents=True, exist_ok=True)
        svc, timer = render_systemd(pkm, root, when)
        (d / f"{UNIT}.service").write_text(svc)
        (d / f"{UNIT}.timer").write_text(timer)
        for cmd in (("daemon-reload",), ("enable", "--now", f"{UNIT}.timer")):
            r = _sh(run, "systemctl", "--user", *cmd)
            _need(r, "systemctl", "Install systemd or use cron.")
            if r.returncode != 0:
                raise ScheduleError(f"systemctl {cmd[0]} failed: {(r.stderr or '').strip()}")
        return (f"Scheduled daily at {hhmm} with a systemd user timer. "
                f"Log: run `journalctl --user -u {UNIT}.service`.\n"
                "The timer does not run while you are logged out. "
                "To change that, run `loginctl enable-linger $USER`.")
    kept, _ = _crontab(run)
    _write_crontab(run, [*kept, render_cron(pkm, root, when)])
    return f"Scheduled daily at {hhmm} with cron. Log: {_log(root, 'cron.log')}"


def remove(run=subprocess.run, *, home: Path | None = None, platform: str | None = None) -> str:
    hm, plat = Path(home) if home else Path.home(), platform or sys.platform
    backend = _backend(plat, run)
    if backend == "launchd":
        _sh(run, "launchctl", "bootout", f"gui/{os.getuid()}/{LABEL}")
        (hm / "Library" / "LaunchAgents" / f"{LABEL}.plist").unlink(missing_ok=True)
    elif backend == "systemd":
        _sh(run, "systemctl", "--user", "disable", "--now", f"{UNIT}.timer")
        for ext in ("service", "timer"):
            (hm / ".config" / "systemd" / "user" / f"{UNIT}.{ext}").unlink(missing_ok=True)
        _sh(run, "systemctl", "--user", "daemon-reload")
    else:
        kept, found = _crontab(run)
        if found:
            _write_crontab(run, kept)
    return f"Schedule removed ({backend})."


def status(run=subprocess.run, *, home: Path | None = None, platform: str | None = None) -> str:
    hm, plat = Path(home) if home else Path.home(), platform or sys.platform
    backend = _backend(plat, run)
    if backend == "launchd":
        plist = hm / "Library" / "LaunchAgents" / f"{LABEL}.plist"
        if not plist.is_file():
            return "Schedule: not installed (launchd)."
        t = plistlib.loads(plist.read_bytes())["StartCalendarInterval"]
        r = _sh(run, "launchctl", "print", f"gui/{os.getuid()}/{LABEL}")
        loaded = "loaded" if r.returncode == 0 else f"not loaded (launchctl exit {r.returncode})"
        return f"Schedule: installed (launchd), daily at {t['Hour']:02d}:{t['Minute']:02d}, {loaded}."
    if backend == "systemd":
        timer = hm / ".config" / "systemd" / "user" / f"{UNIT}.timer"
        if not timer.is_file():
            return "Schedule: not installed (systemd)."
        m = re.search(r"OnCalendar=\S+ (\d\d:\d\d)", timer.read_text())
        r = _sh(run, "systemctl", "--user", "is-enabled", f"{UNIT}.timer")
        return (f"Schedule: installed (systemd), daily at {m[1] if m else '?'}, "
                f"{'enabled' if r.returncode == 0 else 'not enabled'}.")
    r = _sh(run, "crontab", "-l")
    _need(r, "crontab", "Install cron or use systemd.")
    mine = [x for x in (r.stdout or "").splitlines() if x.rstrip().endswith(TAG)]
    if not mine:
        return "Schedule: not installed (cron)."
    f = mine[0].split()
    return f"Schedule: installed (cron), daily at {int(f[1]):02d}:{int(f[0]):02d}."
