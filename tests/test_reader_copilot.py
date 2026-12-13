import os
import shutil
import time
from pathlib import Path

from agent_memory.cursor import Cursor
from agent_memory.readers import copilot

FIX = Path(__file__).parent / "fixtures" / "copilot"
FUTURE = time.time() + 10 * 3600


def test_read_mapsRoles(tmp_path):
    rows = list(copilot.read_new(FIX, Cursor(tmp_path), FUTURE, 2))
    assert [r.role for r in rows] == ["user", "assistant", "tool_use", "tool_result", "sidechain:assistant", "assistant"]
    assert rows[3].tool_name == "ls" and rows[3].tool_output == "one.txt two.txt"
    assert rows[0].session_id == "11111111-demo" and rows[0].project_dir == "/Users/demo/proj"
    assert rows[0].text == "What is in the demo folder?"
    assert rows[0].started_at == "2026-10-04T12:00:00.000Z"


def test_read_quietHours(tmp_path):
    src = tmp_path / "src"
    shutil.copytree(FIX, src)
    now = time.time()
    for f in src.rglob("events.jsonl"):
        os.utime(f, (now - 600, now - 600))
    assert list(copilot.read_new(src, Cursor(tmp_path), now, 2)) == []
    assert list(copilot.read_new(src, Cursor(tmp_path), now + 7200, 2))


def test_read_secondRunYieldsNothing(tmp_path):
    c = Cursor(tmp_path)
    assert list(copilot.read_new(FIX, c, FUTURE, 2))
    assert list(copilot.read_new(FIX, c, FUTURE, 2)) == []


def test_read_appended(tmp_path):
    src = tmp_path / "src"
    shutil.copytree(FIX, src)
    c = Cursor(tmp_path)
    list(copilot.read_new(src, c, FUTURE, 2))
    with open(src / "11111111-demo" / "events.jsonl", "a") as fh:
        fh.write('{"type":"user.message","data":{"content":"thanks"},"id":"e9","timestamp":"2026-10-04T13:00:00.000Z"}\n')
    rows = list(copilot.read_new(src, c, FUTURE, 2))
    assert [r.text for r in rows] == ["thanks"] and rows[0].seq == 6


def test_harvest_flagsCopilotBatchSession(tmp_path):
    import json

    import duckdb

    from agent_memory.harvest import harvest
    ts = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(time.time() - 86400))
    d = tmp_path / "src" / "b1"
    d.mkdir(parents=True)
    (d / "workspace.yaml").write_text("id: b1\ncwd: /Users/demo/proj\n")
    ev = lambda t, data: json.dumps({"type": t, "data": data, "id": t, "timestamp": ts})
    (d / "events.jsonl").write_text("\n".join([
        ev("session.start", {"sessionId": "b1", "startTime": ts, "context": {"cwd": "/Users/demo/proj"}}),
        ev("user.message", {"content": "PKM_BATCH\nsummarise"}),
        ev("assistant.message", {"messageId": "m1", "content": "ok"}),
    ]) + "\n")
    harvest(tmp_path / "root", time.time() + 10 * 3600, {"copilot": (copilot.read_new, tmp_path / "src")})
    assert duckdb.sql(f"select bool_and(batch), count(*) from read_parquet('{tmp_path}/root/bronze/**/*.parquet')").fetchall() == [(True, 2)]
