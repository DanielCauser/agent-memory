import json
import os
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from agent_memory import extract, runner
from agent_memory.runner import run_pipeline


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
    for k, v in {"HOME": str(home), "FAKE_DIR": str(fake), "PKM_REGISTRY": str(registry),
                 "PATH": f"{bindir}:{os.environ['PATH']}", "ANTHROPIC_API_KEY": "sk-leak",
                 "PKM_MODEL_HEALTH_URL": "http://127.0.0.1:9/v1/models"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("PKM_EXTRA_PATH", raising=False)
    (pkm_root / "config.toml").write_text('extract_cmd = "pi -p"\nmerge_cmd = "claude -p"\n')
    (pkm_root / "gold").mkdir()
    (pkm_root / "gold" / "index.md").write_text("# index\n")
    return pkm_root, fake, monkeypatch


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


def rows(root):
    p = root / ".state" / "runs.jsonl"
    return [json.loads(ln) for ln in p.read_text().splitlines()] if p.exists() else []


def calls(fake):
    p = fake / "calls.log"
    return p.read_text().splitlines() if p.exists() else []


def test_run_noNewSessions_noopWithoutModels(env, lm_up):
    root, fake, mp = env
    mp.setenv("PKM_MODEL_HEALTH_URL", lm_up)
    assert run_pipeline(root) == 0
    last = rows(root)[-1]
    assert (last["stage"], last["harness"], last["status"]) == ("daily", "all", "noop")
    assert [x["stage"] for x in rows(root)].count("daily") == 1
    assert calls(fake) == []
    assert not (root / ".state" / "lock").exists()
    assert list((root / ".state" / "logs").glob("daily-*.log"))


def test_run_extractFails_mergeNotRun(env, lm_up):
    root, fake, mp = env
    mp.setenv("PKM_MODEL_HEALTH_URL", lm_up)
    bad = root / "bronze" / "harness=x" / "month=2026-11"
    bad.mkdir(parents=True)
    (bad / "bad.parquet").write_bytes(b"not parquet")
    seed_merge(root)  # pending candidates: merge would call claude if it ran
    cur = root / ".state" / "cursors.json"
    cur.parent.mkdir(parents=True, exist_ok=True)
    cur.write_text(json.dumps({"extract": {"done": {"claude:s1": 4}, "parked": []}}))
    before = cur.read_text()
    assert run_pipeline(root) == 1
    assert "merge" not in [x["stage"] for x in rows(root)]
    assert calls(fake) == []
    last = rows(root)[-1]
    assert (last["stage"], last["status"]) == ("daily", "error")
    assert "extract" in last["error"]
    assert cur.read_text() == before
    assert not (root / ".state" / "lock").exists()


def test_run_stageRaises_stopsLaterStagesAndWritesErrorRow(env, monkeypatch):
    root, fake, mp = env
    ran = []

    def boom():
        raise RuntimeError("kaput")

    monkeypatch.setattr(runner, "_stages", lambda: [
        ("harvest", lambda: ran.append("harvest") or 0), ("extract", boom),
        ("projects", lambda: ran.append("projects") or 0)])
    assert run_pipeline(root) == 1
    assert ran == ["harvest"]
    last = rows(root)[-1]
    assert (last["status"], last["error"]) == ("error", "extract failed")
    assert "kaput" in next((root / ".state" / "logs").glob("daily-*.log")).read_text()
    assert not (root / ".state" / "lock").exists()


def test_run_lockHeld_exits(env):
    root, fake, mp = env
    (root / ".state" / "lock").mkdir(parents=True)
    assert run_pipeline(root) == 1
    last = rows(root)[-1]
    assert (last["stage"], last["status"], last["error"]) == ("daily", "skipped", "lock held")
    assert [x["stage"] for x in rows(root)] == ["daily"]
    assert (root / ".state" / "lock").exists()  # not ours, left alone


def test_run_staleLock_isRetaken(env, lm_up):
    root, fake, mp = env
    mp.setenv("PKM_MODEL_HEALTH_URL", lm_up)
    lock = root / ".state" / "lock"
    lock.mkdir(parents=True)
    old = os.stat(lock).st_mtime - 7 * 3600
    os.utime(lock, (old, old))
    assert run_pipeline(root) == 0
    assert rows(root)[-1]["status"] == "noop"
    assert not lock.exists()
    assert not list((root / ".state").glob("lock.stale.*"))


def test_run_lmStudioDown_skippedRow(env):
    root, fake, mp = env
    assert run_pipeline(root) == 0
    rs = rows(root)
    assert any(x["stage"] == "extract" and x["status"] == "skipped" for x in rs)
    assert any(x["stage"] == "merge" and x["status"] == "ok" for x in rs)  # pipeline continued
    assert (rs[-1]["stage"], rs[-1]["status"]) == ("daily", "skipped")
    assert calls(fake) == []


def test_run_lmStudioDown_mergeHadWork_isOk(env):
    root, fake, mp = env
    seed_merge(root)
    assert run_pipeline(root) == 0
    last = rows(root)[-1]
    assert (last["stage"], last["status"]) == ("daily", "ok")
    assert last["error"] == "extract skipped (model server down); merge ran"
    assert calls(fake) == ["claude 1 key=unset"]


def test_run_minimalPath_resolvesFakesFromHomeAndNewestFnm(env, lm_up):
    root, fake, mp = env
    home = Path(os.environ["HOME"])
    (home / ".local" / "bin").mkdir(parents=True)
    for d in ("v9.0.0", "v10.0.0"):
        (home / ".local/share/fnm/node-versions" / d / "installation/bin").mkdir(parents=True)

    def mk(path, tag):
        path.write_text(f'#!/bin/bash\necho "{tag} $PKM_BATCH key=${{ANTHROPIC_API_KEY:-unset}}" >> "$FAKE_DIR/calls.log"\necho "VERDICT: NONE"\n')
        path.chmod(0o755)

    mk(home / ".local/bin/claude", "home-claude")
    mk(home / ".local/share/fnm/node-versions/v9.0.0/installation/bin/pi", "fnm9-pi")
    mk(home / ".local/share/fnm/node-versions/v10.0.0/installation/bin/pi", "fnm10-pi")
    mp.setenv("PATH", "/usr/bin:/bin")
    mp.setenv("PKM_MODEL_HEALTH_URL", lm_up)
    seed_merge(root)
    assert run_pipeline(root) == 0
    assert calls(fake) == ["home-claude 1 key=unset"]
    log = next((root / ".state" / "logs").glob("daily-*.log")).read_text()
    assert f"pi: {home}/.local/share/fnm/node-versions/v10.0.0/installation/bin/pi" in log
    assert f"claude: {home}/.local/bin/claude" in log


def test_run_extraPath_comesFirst(env):
    root, fake, mp = env
    seen = []
    mp.setenv("PKM_EXTRA_PATH", "/extra/bin")
    mp.setattr(runner, "_stages", lambda: [("harvest", lambda: seen.append(os.environ["PATH"]) or 0)])
    assert run_pipeline(root) == 0
    assert seen[0].startswith("/extra/bin:")


def test_run_envSetDuringAndRestoredAfter(env):
    root, fake, mp = env
    mp.delenv("PKM_BATCH", raising=False)
    path_before = os.environ["PATH"]
    seen = []
    mp.setattr(runner, "_stages", lambda: [("harvest", lambda: seen.append(
        (os.environ.get("PKM_BATCH"), os.environ.get("ANTHROPIC_API_KEY"), os.environ["PKM_ROOT"])) or 0)])
    assert run_pipeline(root) == 0
    assert seen == [("1", None, str(root))]
    assert "PKM_BATCH" not in os.environ
    assert os.environ["ANTHROPIC_API_KEY"] == "sk-leak"
    assert os.environ["PATH"] == path_before


def test_run_candidates_mergeRunsWithBatchEnvAndNoApiKey(env, lm_up):
    root, fake, mp = env
    mp.setenv("PKM_MODEL_HEALTH_URL", lm_up)
    seed_merge(root)
    assert run_pipeline(root) == 0
    assert calls(fake) and all(c == "claude 1 key=unset" for c in calls(fake))
    assert rows(root)[-1]["status"] == "ok"


def test_run_nonVaultRoot_refusedAndUntouched(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "h"))
    root = tmp_path / "plain"
    root.mkdir()
    (root / "f.txt").write_text("x")
    monkeypatch.setattr(runner, "_stages", lambda: pytest.fail("no stage may run"))
    assert run_pipeline(root) == 1
    assert sorted(p.name for p in root.rglob("*")) == ["f.txt"]
    missing = tmp_path / "absent"
    assert run_pipeline(missing) == 1
    assert not missing.exists()


def test_run_nonVault_messageSaysInit(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path / "h"))
    assert run_pipeline(tmp_path / "nope") == 1
    assert "Not a vault" in capsys.readouterr().err


def test_run_upstreamRemote_refusedNoStageCalled(env, monkeypatch):
    from agent_memory.guard import UPSTREAM
    root, fake, mp = env
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "remote", "add", "origin", UPSTREAM], check=True)
    mp.setattr(runner, "_stages", lambda: pytest.fail("no stage may run"))
    assert run_pipeline(root) == 1
    assert not (root / ".state").exists()


def test_run_baseExceptions_summaryWrittenLockReleased(env):
    root, fake, mp = env
    mp.setattr(runner, "_stages", lambda: [("harvest", lambda: (_ for _ in ()).throw(SystemExit(3)))])
    assert run_pipeline(root) == 1
    assert rows(root)[-1]["error"] == "harvest failed"
    assert not (root / ".state" / "lock").exists()

    def intr():
        raise KeyboardInterrupt

    mp.setattr(runner, "_stages", lambda: [("harvest", intr)])
    with pytest.raises(KeyboardInterrupt):
        run_pipeline(root)
    assert [r["status"] for r in rows(root)] == ["error", "error"]
    assert not (root / ".state" / "lock").exists()


def test_projects_registryEnvOverride(pkm_root, monkeypatch, tmp_path):
    reg = tmp_path / "index.json"
    reg.write_text(json.dumps({"plans": [{"id": "p1", "status": "planned", "title": "T"}]}))
    monkeypatch.setenv("PKM_REGISTRY", str(reg))
    from agent_memory import projects
    assert projects.main() == 0
    assert (pkm_root / "gold" / "projects" / "p1.md").exists()


def test_modelUp_emptyUrl_noCheck(monkeypatch):
    def fail(*a, **k):
        raise AssertionError("must not call the network")
    monkeypatch.setattr(extract.urllib.request, "urlopen", fail)
    assert extract.model_up("") is True


def test_modelHealthUrl_envOverridesConfig(pkm_root, monkeypatch):
    (pkm_root / "config.toml").write_text('[extract]\nmodel_health_url = "http://cfg.invalid/v1"\n')
    seen = []
    monkeypatch.setattr(extract, "model_up", lambda url: seen.append(url) or True)
    monkeypatch.delenv("PKM_MODEL_HEALTH_URL", raising=False)
    extract.extract(pkm_root)
    monkeypatch.setenv("PKM_MODEL_HEALTH_URL", "http://env.invalid/v1")
    extract.extract(pkm_root)
    assert seen == ["http://cfg.invalid/v1", "http://env.invalid/v1"]


def test_run_extractErrorRow_stopsLaterStages(env, lm_up, monkeypatch):
    root, fake, mp = env
    mp.setenv("PKM_MODEL_HEALTH_URL", lm_up)
    stages = []
    row = extract.RunRow("t", "extract", "all", "error", 0, 0, "extract command failed (exit code 1)")
    monkeypatch.setattr(extract, "extract", lambda r: row)
    monkeypatch.setattr(runner, "_stages", lambda: [
        ("extract", extract.main), ("merge", lambda: stages.append("merge") or 0)])
    assert run_pipeline(root) == 1
    assert stages == []
    assert rows(root)[-1]["status"] == "error"
