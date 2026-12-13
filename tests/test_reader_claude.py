import os
import shutil
import time
from pathlib import Path

from agent_memory.cursor import Cursor
from agent_memory.readers import claude_code

FIX = Path(__file__).parent / "fixtures" / "claude"
FUTURE = time.time() + 10 * 3600  # "now" far enough ahead that fixtures are quiet


def run(src, tmp, now=FUTURE):
    return list(claude_code.read_new(src, Cursor(tmp), now, 2))


def test_read_mapsRolesAndToolCalls(tmp_path):
    rows = [r for r in run(FIX, tmp_path) if r.session_id == "sess-1"]
    assert [r.role for r in rows] == ["user", "assistant", "tool_use", "tool_result", "assistant"]
    tu, tr = rows[2], rows[3]
    assert tu.tool_name == "Bash" and "ls widgets" in tu.tool_input
    assert tr.tool_name == "Bash" and tr.tool_output == "a.txt\nb.txt"
    assert rows[0].project_dir == "/Users/demo/proj" and rows[0].harness == "claude"
    assert [r.seq for r in rows] == list(range(5))
    assert rows[0].started_at == "2026-10-01T10:00:01.000Z"


def test_read_skipsFileModifiedWithinQuietHours(tmp_path):
    src = tmp_path / "src"
    shutil.copytree(FIX, src)
    now = time.time()
    for f in src.rglob("*.jsonl"):
        os.utime(f, (now - 3600, now - 3600))  # modified 1h ago: still within quiet window
    assert list(claude_code.read_new(src, Cursor(tmp_path), now, 2)) == []
    assert list(claude_code.read_new(src, Cursor(tmp_path), now + 7200, 2))


def test_read_secondRunYieldsNothing(tmp_path):
    c = Cursor(tmp_path)
    assert list(claude_code.read_new(FIX, c, FUTURE, 2))
    assert list(claude_code.read_new(FIX, c, FUTURE, 2)) == []


def test_read_appendedLines_yieldOnlyNew(tmp_path):
    src = tmp_path / "src"
    shutil.copytree(FIX / "-Users-demo-proj", src / "-Users-demo-proj")
    c = Cursor(tmp_path)
    first = list(claude_code.read_new(src, c, FUTURE, 2))
    with open(src / "-Users-demo-proj" / "sess-1.jsonl", "a") as f:
        f.write('{"type":"user","sessionId":"sess-1","cwd":"/Users/demo/proj","timestamp":"2026-10-01T11:00:00.000Z","message":{"role":"user","content":"one more"}}\n')
    new = list(claude_code.read_new(src, c, FUTURE, 2))
    assert [r.text for r in new] == ["one more"]
    assert new[0].seq == 5 and new[0].started_at == "2026-10-01T10:00:01.000Z"
    assert len(first) == 7


def test_read_truncatedLastLine_ignoredUntilComplete(tmp_path):
    src = tmp_path / "src"
    shutil.copytree(FIX / "half", src / "half")
    c = Cursor(tmp_path)
    rows = list(claude_code.read_new(src, c, FUTURE, 2))
    assert [r.text for r in rows] == ["first line complete"]
    with open(src / "half" / "h1.jsonl", "a") as f:
        f.write('xt","text":"now whole"}]}}\n')
    rows = list(claude_code.read_new(src, c, FUTURE, 2))
    assert [r.text for r in rows] == ["now whole"]


def test_read_sidechainTagged(tmp_path):
    rows = [r for r in run(FIX, tmp_path) if r.role.startswith("sidechain:")]
    assert [r.role for r in rows] == ["sidechain:user", "sidechain:assistant"]
    assert rows[0].session_id == "sess-1:abc"


def test_harvest_flagsClaudeBatchSession(tmp_path):
    import json

    from agent_memory.harvest import harvest
    ts = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(time.time() - 86400))
    d = tmp_path / "src" / "-Users-demo-proj"
    d.mkdir(parents=True)
    mk = lambda t, role, text: json.dumps({"type": t, "sessionId": "b1", "cwd": "/Users/demo/proj", "timestamp": ts, "message": {"role": role, "content": [{"type": "text", "text": text}]}})
    (d / "b1.jsonl").write_text(mk("user", "user", "PKM_BATCH\nsummarise") + "\n" + mk("assistant", "assistant", "ok") + "\n")
    harvest(tmp_path / "root", time.time() + 10 * 3600, {"claude": (claude_code.read_new, tmp_path / "src")})
    import duckdb
    assert duckdb.sql(f"select bool_and(batch), count(*) from read_parquet('{tmp_path}/root/bronze/**/*.parquet')").fetchall() == [(True, 2)]
