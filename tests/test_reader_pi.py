import os
import shutil
import time
from pathlib import Path

from agent_memory.cursor import Cursor
from agent_memory.readers import pi

FIX = Path(__file__).parent / "fixtures" / "pi"
FUTURE = time.time() + 10 * 3600


def test_read_mapsRoles(tmp_path):
    rows = list(pi.read_new(FIX, Cursor(tmp_path), FUTURE, 2))
    assert [r.role for r in rows] == ["user", "tool_use", "tool_result", "assistant"]
    assert rows[1].tool_name == "bash" and "cat demo.txt" in rows[1].tool_input
    assert rows[2].tool_output == "hello demo"
    assert rows[0].session_id == "pi-1" and rows[0].project_dir == "/Users/demo/proj"
    assert rows[0].started_at == "2026-10-03T08:00:00.000Z"


def test_read_quietHours(tmp_path):
    src = tmp_path / "src"
    shutil.copytree(FIX, src)
    now = time.time()
    for f in src.rglob("*.jsonl"):
        os.utime(f, (now - 600, now - 600))
    assert list(pi.read_new(src, Cursor(tmp_path), now, 2)) == []
    assert list(pi.read_new(src, Cursor(tmp_path), now + 7200, 2))


def test_read_secondRunYieldsNothing(tmp_path):
    c = Cursor(tmp_path)
    assert list(pi.read_new(FIX, c, FUTURE, 2))
    assert list(pi.read_new(FIX, c, FUTURE, 2)) == []


def test_read_appended(tmp_path):
    src = tmp_path / "src"
    shutil.copytree(FIX, src)
    c = Cursor(tmp_path)
    list(pi.read_new(src, c, FUTURE, 2))
    f = next(src.rglob("*.jsonl"))
    with open(f, "a") as fh:
        fh.write('{"type":"message","id":"a7","timestamp":"2026-10-03T09:00:00.000Z","message":{"role":"user","content":[{"type":"text","text":"thanks"}]}}\n')
    rows = list(pi.read_new(src, c, FUTURE, 2))
    assert [r.text for r in rows] == ["thanks"]
    assert rows[0].session_id == "pi-1" and rows[0].seq == 4
