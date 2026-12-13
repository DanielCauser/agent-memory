import json
import sqlite3
import time
from pathlib import Path

from agent_memory.cursor import Cursor
from agent_memory.readers import opencode

NOW_MS = int((time.time() - 10 * 3600) * 1000)  # a session last touched 10h ago
FUTURE = time.time()


def build(root: Path, updated=NOW_MS):
    con = sqlite3.connect(root / "opencode.db")
    con.executescript(
        """create table session(id text primary key, project_id text, parent_id text, directory text,
             time_created integer, time_updated integer);
           create table message(id text primary key, session_id text, time_created integer, data text);
           create table part(id text primary key, message_id text, session_id text, time_created integer, data text);"""
    )
    con.execute("insert into session values('s1','p',null,'/Users/demo/proj',?,?)", (NOW_MS - 5000, updated))
    con.execute("insert into session values('s2','p','s1','/Users/demo/proj',?,?)", (NOW_MS - 4000, updated))
    for mid, role in (("m1", "user"), ("m2", "assistant")):
        con.execute("insert into message values(?,?,?,?)", (mid, "s1", NOW_MS, json.dumps({"role": role})))
    con.execute("insert into message values('m3','s2',?,?)", (NOW_MS, json.dumps({"role": "assistant"})))
    parts = [
        ("p1", "m1", "s1", NOW_MS + 1, {"type": "text", "text": "List demo files"}),
        ("p2", "m2", "s1", NOW_MS + 2, {"type": "reasoning", "text": "thinking"}),
        ("p3", "m2", "s1", NOW_MS + 3, {"type": "tool", "tool": "bash", "state": {"status": "completed", "input": {"command": "ls"}, "output": "a b"}}),
        ("p4", "m2", "s1", NOW_MS + 4, {"type": "text", "text": "Found a and b."}),
        ("p5", "m3", "s2", NOW_MS + 5, {"type": "text", "text": "sub work"}),
    ]
    for pid, mid, sid, t, d in parts:
        con.execute("insert into part values(?,?,?,?,?)", (pid, mid, sid, t, json.dumps(d)))
    con.commit()
    con.close()


def test_read_mapsRoles(tmp_path):
    build(tmp_path)
    rows = list(opencode.read_new(tmp_path, Cursor(tmp_path / "st"), FUTURE, 2))
    s1 = [r for r in rows if r.session_id == "s1"]
    assert [r.role for r in s1] == ["user", "tool_use", "tool_result", "assistant"]
    assert s1[2].tool_name == "bash" and s1[2].tool_output == "a b"
    assert s1[0].project_dir == "/Users/demo/proj"
    assert [r.role for r in rows if r.session_id == "s2"] == ["sidechain:assistant"]


def test_read_quietHours(tmp_path):
    build(tmp_path, updated=int((time.time() - 600) * 1000))
    assert list(opencode.read_new(tmp_path, Cursor(tmp_path / "st"), time.time(), 2)) == []


def test_read_secondRunYieldsNothing(tmp_path):
    build(tmp_path)
    c = Cursor(tmp_path / "st")
    assert list(opencode.read_new(tmp_path, c, FUTURE, 2))
    assert list(opencode.read_new(tmp_path, c, FUTURE, 2)) == []


def test_read_appended(tmp_path):
    build(tmp_path)
    c = Cursor(tmp_path / "st")
    list(opencode.read_new(tmp_path, c, FUTURE, 2))
    con = sqlite3.connect(tmp_path / "opencode.db")
    con.execute("insert into part values('p6','m2','s1',?,?)", (NOW_MS + 9, json.dumps({"type": "text", "text": "later"})))
    con.execute("update session set time_updated=? where id='s1'", (NOW_MS + 10,))
    con.commit()
    con.close()
    rows = list(opencode.read_new(tmp_path, c, FUTURE, 2))
    assert [r.text for r in rows] == ["later"] and rows[0].seq == 4


def test_harvest_flagsOpencodeBatchSession(tmp_path):
    import duckdb

    from agent_memory.harvest import harvest
    build(tmp_path)
    con = sqlite3.connect(tmp_path / "opencode.db")
    con.execute("update part set data=? where id='p1'", (json.dumps({"type": "text", "text": "PKM_BATCH\nsummarise"}),))
    con.commit()
    con.close()
    harvest(tmp_path / "root", time.time() + 10 * 3600, {"opencode": (opencode.read_new, tmp_path)})
    got = dict(duckdb.sql(f"select session_id, bool_and(batch) from read_parquet('{tmp_path}/root/bronze/**/*.parquet') group by 1").fetchall())
    assert got["s1"] is True
