import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from agent_memory.bronze import Message, write_messages
from agent_memory.extract import extract, parse_reply

HERE = Path(__file__).resolve().parent
FAKE = f"{sys.executable} {HERE / 'fake_extract_cmd.py'}"


def up():
    return True


def down():
    return False


def make_session(root, sid, project_dir="/Users/test/Projects/acme", n=5, batch=False, harness="claude",
                 day="2026-11-10", start=0):
    rows = []
    for i in range(start, start + n):
        role = "user" if i % 2 == 0 else "assistant"
        rows.append(Message(harness, sid, project_dir, f"{day}T10:00:00Z", f"{day}T10:00:%02dZ" % i,
                            i, role, f"message {i} of {sid}", batch=batch))
    write_messages(rows, root)


def setup(root, monkeypatch, tmp_path):
    (root / "config.toml").write_text(f'extract_cmd = "{FAKE}"\nmax_chars = 45000\n[scope_map]\n"/Users/test/personal" = "personal"\n')
    fake_dir = tmp_path / "fake"
    fake_dir.mkdir(exist_ok=True)
    monkeypatch.setenv("FAKE_DIR", str(fake_dir))
    return fake_dir


def reply(fake_dir, sid, *cands, verdict="VERDICT: CANDIDATES"):
    lines = ["CANDIDATE: " + json.dumps(c) for c in cands]
    (fake_dir / f"{sid}.txt").write_text("\n".join(lines + [verdict]) + "\n")


def good(**kw):
    c = {"category": "correction", "claim": "Do not force-push to main; open a pull request.",
         "seq_from": 1, "seq_to": 2, "snippet": "message 1", "project": None, "confidence": 0.8}
    c.update(kw)
    return c


def silver_rows(root):
    rows = []
    for f in sorted((root / "silver").glob("*.jsonl")) if (root / "silver").exists() else []:
        rows += [json.loads(line) for line in f.read_text().splitlines() if line]
    return rows


def test_extract_writesCandidatesWithEvidence(pkm_root, monkeypatch, tmp_path):
    fake = setup(pkm_root, monkeypatch, tmp_path)
    make_session(pkm_root, "s1")
    reply(fake, "s1", good())
    row = extract(pkm_root, lm_check=up)
    assert (row.stage, row.status, row.sessions) == ("extract", "ok", 1)
    [c] = silver_rows(pkm_root)
    assert set(c) == {"id", "category", "claim", "evidence", "project", "scope", "confidence", "harness", "created"}
    assert c["category"] == "correction" and c["harness"] == "claude" and c["scope"] == "work"
    assert c["evidence"] == {"session_id": "s1", "seq_from": 1, "seq_to": 2, "snippet": "message 1"}
    assert (fake / "calls.log").read_text().strip() == "s1 PKM_BATCH=1"
    runs = [json.loads(x) for x in (pkm_root / ".state" / "runs.jsonl").read_text().splitlines()]
    assert runs[-1]["stage"] == "extract"
    # second run: nothing new, no model call, no duplicate
    extract(pkm_root, lm_check=up)
    assert len(silver_rows(pkm_root)) == 1
    assert (fake / "calls.log").read_text().count("\n") == 1


def test_extract_secretInClaim_droppedAndLogged(pkm_root, monkeypatch, tmp_path):
    fake = setup(pkm_root, monkeypatch, tmp_path)
    make_session(pkm_root, "s1")
    token = "ghp_" + "A1b2" * 9
    reply(fake, "s1", good(claim=f"Use token {token} for the API"), good(snippet=f"Bearer {'x' * 30}"),
          good(claim="Keep this clean claim"))
    extract(pkm_root, lm_check=up)
    assert [c["claim"] for c in silver_rows(pkm_root)] == ["Keep this clean claim"]
    drops = (pkm_root / ".state" / "secret-drops.jsonl").read_text()
    assert "github-pat" in drops and "bearer" in drops
    assert token not in drops
    for f in (pkm_root / "silver").glob("*"):
        assert token not in f.read_text()


def test_extract_unparseableReply_noCandidate(pkm_root, monkeypatch, tmp_path):
    fake = setup(pkm_root, monkeypatch, tmp_path)
    make_session(pkm_root, "s1")
    (fake / "s1.txt").write_text("CANDIDATE: " + json.dumps(good()) + "\nthat is all I found\n")  # no VERDICT line
    row = extract(pkm_root, lm_check=up)
    assert row.status == "ok"
    assert silver_rows(pkm_root) == []
    assert parse_reply("hello")[0] == "unparseable"
    assert parse_reply("VERDICT: NONE") == ("ok", [])


def test_extract_batchSessionsSkipped(pkm_root, monkeypatch, tmp_path):
    fake = setup(pkm_root, monkeypatch, tmp_path)
    make_session(pkm_root, "b1", batch=True)
    reply(fake, "b1", good())
    row = extract(pkm_root, lm_check=up)
    assert row.sessions == 0
    assert not (fake / "calls.log").exists()
    assert silver_rows(pkm_root) == []


def calls(fake):
    f = fake / "calls.log"
    return [ln.split()[0] for ln in f.read_text().splitlines()] if f.exists() else []


def test_extract_shortSession_notSentAndNoDoneEntry(pkm_root, monkeypatch, tmp_path):
    fake = setup(pkm_root, monkeypatch, tmp_path)
    make_session(pkm_root, "short", n=4)  # 2 user messages
    reply(fake, "short", good())
    extract(pkm_root, lm_check=up)
    assert calls(fake) == []
    assert silver_rows(pkm_root) == []
    cur = pkm_root / ".state" / "cursors.json"
    assert "claude:short" not in (json.loads(cur.read_text()).get("extract", {}).get("done", {}) if cur.exists() else {})


def test_extract_shortSessionGrowsToThreeUsers_processed(pkm_root, monkeypatch, tmp_path):
    fake = setup(pkm_root, monkeypatch, tmp_path)
    make_session(pkm_root, "grow", n=4)
    reply(fake, "grow", good())
    extract(pkm_root, lm_check=up)
    assert calls(fake) == []
    make_session(pkm_root, "grow", n=2, start=4)  # seq 4 user, 5 assistant -> 3 user messages
    row = extract(pkm_root, lm_check=up)
    assert calls(fake) == ["grow"]
    assert row.sessions == 1


def test_extract_onlyShortSessionsPending_noOpRun(pkm_root, monkeypatch, tmp_path):
    fake = setup(pkm_root, monkeypatch, tmp_path)
    make_session(pkm_root, "a", n=2)
    make_session(pkm_root, "b", n=4)
    row = extract(pkm_root, lm_check=up)
    assert (row.status, row.sessions, row.messages) == ("ok", 0, 0)
    assert calls(fake) == []
    assert not (pkm_root / ".state" / "extract-status.md").exists()


def test_extract_newestSessionFirst(pkm_root, monkeypatch, tmp_path):
    fake = setup(pkm_root, monkeypatch, tmp_path)
    make_session(pkm_root, "old", day="2026-11-01")
    make_session(pkm_root, "new", day="2026-11-12")
    make_session(pkm_root, "mid", day="2026-11-05", harness="pi")
    extract(pkm_root, lm_check=up)
    assert calls(fake) == ["new", "mid", "old"]


CRASH_SCRIPT = """
import sys
from pathlib import Path
from agent_memory.extract import extract
extract(Path(sys.argv[1]), lm_check=lambda: True)
"""


def test_extract_crashResume_everySessionOnce(pkm_root, monkeypatch, tmp_path):
    fake = setup(pkm_root, monkeypatch, tmp_path)
    ids = [f"s{i}" for i in range(6)]
    for sid in ids:
        make_session(pkm_root, sid)
        reply(fake, sid, good(claim=f"claim for {sid}"))
    repo = HERE.parent
    env = {**os.environ, "PKM_ROOT": str(pkm_root), "PYTHONPATH": str(repo), "TEST_DIE_AFTER": "3"}
    p = subprocess.run([sys.executable, "-c", CRASH_SCRIPT, str(pkm_root)], env=env, cwd=repo)
    assert p.returncode != 0
    assert len(silver_rows(pkm_root)) == 3
    assert "IN PROGRESS" in (pkm_root / ".state" / "extract-status.md").read_text()
    env.pop("TEST_DIE_AFTER")
    p = subprocess.run([sys.executable, "-c", CRASH_SCRIPT, str(pkm_root)], env=env, cwd=repo)
    assert p.returncode == 0
    claims = sorted(c["claim"] for c in silver_rows(pkm_root))
    assert claims == sorted(f"claim for {s}" for s in ids)
    calls = (fake / "calls.log").read_text().split()
    assert sorted(x for x in calls if not x.startswith("PKM")) == sorted(ids)


def test_extract_sessionThatKilledLoopTwice_parked(pkm_root, monkeypatch, tmp_path):
    fake = setup(pkm_root, monkeypatch, tmp_path)
    make_session(pkm_root, "bad")
    make_session(pkm_root, "ok1")
    reply(fake, "bad", good())
    reply(fake, "ok1", good(claim="fine"))
    state = pkm_root / ".state"
    state.mkdir(exist_ok=True)
    (state / "extract-status.md").write_text("# extract run\nstatus: IN PROGRESS\n\n## Queue\n- [ ] claude:bad fp=3\n- [ ] claude:ok1 fp=3\n")
    (state / "extract-attempts.json").write_text(json.dumps({"claude:bad": 2}))
    extract(pkm_root, lm_check=up)
    assert [c["claim"] for c in silver_rows(pkm_root)] == ["fine"]
    assert "bad" not in (fake / "calls.log").read_text()
    cur = json.loads((state / "cursors.json").read_text())
    assert "claude:bad" in cur["extract"]["parked"]
    extract(pkm_root, lm_check=up)  # parked sessions are not re-queued
    assert "bad" not in (fake / "calls.log").read_text()


def test_extract_lmStudioDown_skippedCursorUnchanged(pkm_root, monkeypatch, tmp_path):
    fake = setup(pkm_root, monkeypatch, tmp_path)
    make_session(pkm_root, "s1")
    reply(fake, "s1", good())
    row = extract(pkm_root, lm_check=down)
    assert row.status == "skipped"
    assert not (fake / "calls.log").exists()
    assert silver_rows(pkm_root) == []
    cur = pkm_root / ".state" / "cursors.json"
    assert not cur.exists() or "extract" not in json.loads(cur.read_text())
    row = extract(pkm_root, lm_check=up)  # retried next run
    assert row.status == "ok" and len(silver_rows(pkm_root)) == 1


def test_extract_scopeFromConfigMap_notModel(pkm_root, monkeypatch, tmp_path):
    fake = setup(pkm_root, monkeypatch, tmp_path)
    make_session(pkm_root, "p1", project_dir="/Users/test/personal/garden")
    make_session(pkm_root, "w1", project_dir="/Users/test/Projects/acme")
    reply(fake, "p1", good(scope="work", claim="personal one"))
    reply(fake, "w1", good(scope="personal", claim="work one"))
    extract(pkm_root, lm_check=up)
    got = {c["claim"]: c["scope"] for c in silver_rows(pkm_root)}
    assert got == {"personal one": "personal", "work one": "work"}


def test_extract_snippetCappedAt300(pkm_root, monkeypatch, tmp_path):
    fake = setup(pkm_root, monkeypatch, tmp_path)
    make_session(pkm_root, "s1")
    reply(fake, "s1", good(snippet="x" * 1000))
    extract(pkm_root, lm_check=up)
    [c] = silver_rows(pkm_root)
    assert len(c["evidence"]["snippet"]) == 300


def test_cueLines_picksRuleLikeUserMessagesOnly():
    from agent_memory.extract import cue_lines
    chunk = "\n".join([
        "[0] user: can you check the status",
        "[1] assistant: You should never do that, always check first",
        "[2] user: always give me the links",
        "[3] user: " + "long pasted log never " * 100,
        "[4] user: that is missing something",
    ])
    out = cue_lines(chunk)
    assert "[2] user: always give me the links" in out
    assert "[4] user: that is missing something" in out
    assert "[0]" not in out and "[1]" not in out
    assert all(len(line) <= 420 for line in out.splitlines())


def _cmd_script(tmp_path, body):
    p = tmp_path / "failcmd.py"
    p.write_text(body)
    return f"{sys.executable} {p}"


def _set_cmd(root, cmd):
    (root / "config.toml").write_text(f'extract_cmd = "{cmd}"\nmax_chars = 45000\n')


def _done(root):
    cur = root / ".state" / "cursors.json"
    return json.loads(cur.read_text()).get("extract", {}).get("done", {}) if cur.exists() else {}


@pytest.mark.parametrize("body", [
    "import sys\nsys.stderr.write('not logged in')\nsys.exit(3)\n",
    "pass\n",
])
def test_extract_failingCommand_errorAndSessionRetried(pkm_root, monkeypatch, tmp_path, body):
    fake = setup(pkm_root, monkeypatch, tmp_path)
    make_session(pkm_root, "s1")
    reply(fake, "s1", good())
    _set_cmd(pkm_root, _cmd_script(tmp_path, body))
    row = extract(pkm_root, lm_check=up)
    assert row.status == "error"
    if "exit(3)" in body:
        assert "3" in row.error and "not logged in" in row.error
    assert _done(pkm_root) == {}
    _set_cmd(pkm_root, FAKE)
    row = extract(pkm_root, lm_check=up)
    assert row.status == "ok" and _done(pkm_root) == {"claude:s1": 4}
    assert len(silver_rows(pkm_root)) == 1


def test_extract_commandNotFound_clearMessage(pkm_root, monkeypatch, tmp_path):
    setup(pkm_root, monkeypatch, tmp_path)
    make_session(pkm_root, "s1")
    _set_cmd(pkm_root, "/nonexistent/zzz-extract")
    row = extract(pkm_root, lm_check=up)
    assert row.status == "error"
    assert "extract command not found: /nonexistent/zzz-extract" in row.error
    assert _done(pkm_root) == {}


def test_extract_failureKeepsEarlierSessionsDone(pkm_root, monkeypatch, tmp_path):
    setup(pkm_root, monkeypatch, tmp_path)
    make_session(pkm_root, "new", day="2026-11-11")
    make_session(pkm_root, "old", day="2026-11-10")
    body = ("import sys\nif 'SESSION: old' in sys.argv[-1]:\n    sys.exit(1)\n"
            "print('VERDICT: NONE')\n")
    _set_cmd(pkm_root, _cmd_script(tmp_path, body))
    row = extract(pkm_root, lm_check=up)
    assert row.status == "error"
    assert list(_done(pkm_root)) == ["claude:new"]


def test_extract_failingCommandAndHealthDown_stillSkipped(pkm_root, monkeypatch, tmp_path):
    setup(pkm_root, monkeypatch, tmp_path)
    make_session(pkm_root, "s1")
    _set_cmd(pkm_root, _cmd_script(tmp_path, "import sys\nsys.exit(1)\n"))
    calls_n = []
    def flip():
        calls_n.append(1)
        return len(calls_n) == 1  # up at start, down after the failed call
    row = extract(pkm_root, lm_check=flip)
    assert row.status == "skipped"
