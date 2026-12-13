import json
import os
import plistlib
import shutil
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
DAILY = REPO / "agent_memory" / "daily.sh"
PLIST = REPO / "agent_memory" / "launchd" / "com.example.pkm.daily.plist"


class _Ok(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *a):
        pass


@pytest.fixture
def lm_up():
    srv = HTTPServer(("127.0.0.1", 0), _Ok)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/v1/models"
    srv.shutdown()


@pytest.fixture
def env(pkm_root, tmp_path_factory, monkeypatch):
    home = tmp_path_factory.mktemp("home")  # empty HOME: no harness sources exist, real ~ never read
    fake = tmp_path_factory.mktemp("fake")
    bindir = tmp_path_factory.mktemp("bin")
    for name in ("pi", "claude"):
        f = bindir / name
        f.write_text(f'#!/bin/bash\necho "{name} $PKM_BATCH key=${{ANTHROPIC_API_KEY:-unset}}" >> "$FAKE_DIR/calls.log"\necho "VERDICT: NONE"\n')
        f.chmod(0o755)
    registry = fake / "index.json"
    registry.write_text(json.dumps({"plans": []}))
    e = {**os.environ, "HOME": str(home), "FAKE_DIR": str(fake), "PKM_ROOT": str(pkm_root),
         "PKM_PYTHON": sys.executable, "PKM_REGISTRY": str(registry),
         "PATH": f"{bindir}:{os.environ['PATH']}", "ANTHROPIC_API_KEY": "sk-leak",
         "PKM_MODEL_HEALTH_URL": "http://127.0.0.1:9/v1/models"}
    (pkm_root / "config.toml").write_text('extract_cmd = "pi -p"\nmerge_cmd = "claude -p"\n')
    return pkm_root, fake, e


def seed_merge(root):
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    (root / "gold").mkdir(exist_ok=True)
    (root / "gold" / ".gitkeep").write_text("")
    (root / "curation-rubric.md").write_text("R")
    (root / ".gitignore").write_text("silver/\n.state/\n")
    for c in (["config", "user.email", "t@t"], ["config", "user.name", "t"], ["add", "-A"], ["commit", "-qm", "i"]):
        subprocess.run(["git", "-C", str(root), *c], check=True, capture_output=True)
    (root / "silver").mkdir(exist_ok=True)
    (root / "silver" / "2026-11-15.jsonl").write_text(json.dumps(
        {"id": "c1", "category": "correction", "claim": "x", "evidence": {"snippet": "s"},
         "project": None, "scope": "work", "confidence": 0.8, "harness": "t",
         "created": "2026-11-15T10:00:00Z"}) + "\n")


def run(e):
    return subprocess.run(["/bin/bash", str(DAILY)], env=e, capture_output=True, text=True, cwd="/")


def rows(root):
    p = root / ".state" / "runs.jsonl"
    return [json.loads(ln) for ln in p.read_text().splitlines()] if p.exists() else []


def calls(fake):
    p = fake / "calls.log"
    return p.read_text().splitlines() if p.exists() else []


def test_daily_noNewSessions_noopWithoutModels(env, lm_up):
    root, fake, e = env
    e["PKM_MODEL_HEALTH_URL"] = lm_up
    r = run(e)
    assert r.returncode == 0, r.stderr
    last = rows(root)[-1]
    assert (last["stage"], last["harness"], last["status"]) == ("daily", "all", "noop")
    assert [x["stage"] for x in rows(root)].count("daily") == 1
    assert calls(fake) == []
    assert not (root / ".state" / "lock").exists()
    assert list((root / ".state" / "logs").glob("daily-*.log"))


def test_daily_extractFails_mergeNotRun(env, lm_up):
    root, fake, e = env
    e["PKM_MODEL_HEALTH_URL"] = lm_up
    bad = root / "bronze" / "harness=x" / "month=2026-11"
    bad.mkdir(parents=True)
    (bad / "bad.parquet").write_bytes(b"not parquet")
    seed_merge(root)  # pending candidates: merge would call claude if it ran
    cur = root / ".state" / "cursors.json"
    cur.parent.mkdir(parents=True, exist_ok=True)
    cur.write_text(json.dumps({"extract": {"done": {"claude:s1": 4}, "parked": []}}))
    before = cur.read_text()
    r = run(e)
    assert r.returncode == 1
    stages = [x["stage"] for x in rows(root)]
    assert "merge" not in stages
    assert calls(fake) == []
    last = rows(root)[-1]
    assert (last["stage"], last["status"]) == ("daily", "error")
    assert "extract" in last["error"]
    assert cur.read_text() == before
    assert not (root / ".state" / "lock").exists()


def test_daily_lockHeld_exits(env):
    root, fake, e = env
    (root / ".state" / "lock").mkdir(parents=True)
    r = run(e)
    assert r.returncode != 0
    last = rows(root)[-1]
    assert (last["stage"], last["status"], last["error"]) == ("daily", "skipped", "lock held")
    assert [x["stage"] for x in rows(root)] == ["daily"]
    assert (root / ".state" / "lock").exists()  # not ours, left alone


def test_daily_staleLock_isRetaken(env, lm_up):
    root, fake, e = env
    e["PKM_MODEL_HEALTH_URL"] = lm_up
    lock = root / ".state" / "lock"
    lock.mkdir(parents=True)
    old = os.stat(lock).st_mtime - 7 * 3600
    os.utime(lock, (old, old))
    r = run(e)
    assert r.returncode == 0, r.stderr
    assert rows(root)[-1]["status"] == "noop"
    assert not lock.exists()
    assert not list((root / ".state").glob("lock.stale.*"))


def test_daily_lmStudioDown_skippedRow(env):
    root, fake, e = env
    r = run(e)
    assert r.returncode == 0, r.stderr
    rs = rows(root)
    assert any(x["stage"] == "extract" and x["status"] == "skipped" for x in rs)
    assert any(x["stage"] == "merge" and x["status"] == "ok" for x in rs)  # pipeline continued
    assert (rs[-1]["stage"], rs[-1]["status"]) == ("daily", "skipped")
    assert calls(fake) == []


def test_daily_lmStudioDown_mergeHadWork_isOk(env):
    root, fake, e = env
    seed_merge(root)
    r = run(e)
    assert r.returncode == 0, r.stderr
    last = rows(root)[-1]
    assert (last["stage"], last["status"]) == ("daily", "ok")
    assert last["error"] == "extract skipped (model server down); merge ran"
    assert calls(fake) == ["claude 1 key=unset"]


def test_daily_launchdPath_resolvesFakesFromHomeAndNewestFnm(env, lm_up):
    root, fake, e = env
    home = Path(e["HOME"])
    (home / ".local" / "bin").mkdir(parents=True)
    for d in ("v9.0.0", "v10.0.0"):
        (home / ".local/share/fnm/node-versions" / d / "installation/bin").mkdir(parents=True)

    def mk(path, tag):
        path.write_text(f'#!/bin/bash\necho "{tag} $PKM_BATCH key=${{ANTHROPIC_API_KEY:-unset}}" >> "$FAKE_DIR/calls.log"\necho "VERDICT: NONE"\n')
        path.chmod(0o755)

    mk(home / ".local/bin/claude", "home-claude")
    mk(home / ".local/share/fnm/node-versions/v9.0.0/installation/bin/pi", "fnm9-pi")
    mk(home / ".local/share/fnm/node-versions/v10.0.0/installation/bin/pi", "fnm10-pi")
    e["PATH"] = "/usr/bin:/bin"
    e["PKM_MODEL_HEALTH_URL"] = lm_up
    seed_merge(root)
    r = run(e)
    assert r.returncode == 0, r.stderr
    assert calls(fake) == ["home-claude 1 key=unset"]
    log = next((root / ".state" / "logs").glob("daily-*.log")).read_text()
    assert f"pi: {home}/.local/share/fnm/node-versions/v10.0.0/installation/bin/pi" in log
    assert f"claude: {home}/.local/bin/claude" in log


def test_daily_candidates_mergeRunsWithBatchEnvAndNoApiKey(env, lm_up):
    root, fake, e = env
    e["PKM_MODEL_HEALTH_URL"] = lm_up
    seed_merge(root)
    r = run(e)
    assert r.returncode == 0, r.stderr
    assert calls(fake) and all(c == "claude 1 key=unset" for c in calls(fake))
    assert rows(root)[-1]["status"] == "ok"


def test_projects_registryEnvOverride(pkm_root, monkeypatch, tmp_path):
    reg = tmp_path / "index.json"
    reg.write_text(json.dumps({"plans": [{"id": "p1", "status": "planned", "title": "T"}]}))
    monkeypatch.setenv("PKM_REGISTRY", str(reg))
    from agent_memory import projects
    assert projects.main() == 0
    assert (pkm_root / "gold" / "projects" / "p1.md").exists()


def test_daily_script_isExecutableAndSyntaxClean():
    assert os.access(DAILY, os.X_OK)
    assert subprocess.run(["bash", "-n", str(DAILY)]).returncode == 0


def test_plist_hasRequiredKeys():
    if shutil.which("plutil"):
        assert subprocess.run(["plutil", "-lint", str(PLIST)], capture_output=True).returncode == 0
    d = plistlib.loads(PLIST.read_bytes())
    root = "__REPO__"  # placeholder; the README install step substitutes the clone path
    assert d["Label"] == "com.example.pkm.daily"
    assert d["ProgramArguments"] == ["/bin/bash", "-lc", f"{root}/agent_memory/daily.sh"]
    assert d["StartCalendarInterval"] == {"Hour": 7, "Minute": 30}
    assert d["StandardOutPath"] == d["StandardErrorPath"] == f"{root}/.state/logs/launchd.log"
