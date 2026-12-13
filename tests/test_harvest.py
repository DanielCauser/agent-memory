import json
import time

import duckdb

from agent_memory.bronze import Message
from agent_memory.harvest import harvest

NOW = time.time()


def iso(days_ago):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(NOW - days_ago * 86400))


def fake(rows_fn, key):
    def read_new(src, cursor, now, quiet_hours):
        if cursor.get(key):
            return
        cursor.set(key, {"done": True})
        yield from rows_fn()
    return read_new


def m(h, sid, seq, role, text, days_ago=1):
    return Message(h, sid, "/p", iso(days_ago), iso(days_ago), seq, role, text, source_path="/x")


def broken(src, cursor, now, quiet_hours):
    cursor.set("broken:x", {"half": True})
    raise RuntimeError("boom")
    yield  # pragma: no cover


def count(root):
    return duckdb.sql(f"select count(*) from read_parquet('{root}/bronze/**/*.parquet')").fetchall()[0][0]


def test_harvest_brokenReader_othersStillRun(tmp_path):
    src = tmp_path
    sources = {
        "bad": (broken, src),
        "good": (fake(lambda: [m("good", "s", 0, "user", "hi")], "good:x"), src),
    }
    rows = {r.harness: r for r in harvest(tmp_path / "root", NOW, sources)}
    assert rows["bad"].status == "error" and "boom" in rows["bad"].error
    assert rows["good"].status == "ok" and rows["good"].messages == 1
    cur = json.loads((tmp_path / "root/.state/cursors.json").read_text())
    assert "broken:x" not in cur and "good:x" in cur
    lines = (tmp_path / "root/.state/runs.jsonl").read_text().splitlines()
    assert {json.loads(x)["stage"] for x in lines} == {"harvest"}


def test_harvest_secondRunAddsZeroRows(tmp_path):
    root = tmp_path / "root"
    sources = {"good": (fake(lambda: [m("good", "s", 0, "user", "a"), m("good", "s", 1, "assistant", "b")], "g"), tmp_path)}
    harvest(root, NOW, sources)
    assert count(root) == 2
    second = harvest(root, NOW, sources)
    assert second[0].messages == 0 and count(root) == 2


def test_harvest_batchMarkerSessionsFlagged(tmp_path):
    root = tmp_path / "root"
    rows = lambda: [
        m("good", "b1", 0, "user", "PKM_BATCH\nsummarise things"),
        m("good", "b1", 1, "assistant", "ok"),
        m("good", "h1", 0, "user", "hello"),
    ]
    harvest(root, NOW, {"good": (fake(rows, "g"), tmp_path)})
    got = dict(duckdb.sql(f"select session_id, bool_and(batch) from read_parquet('{root}/bronze/**/*.parquet') group by 1").fetchall())
    assert got == {"b1": True, "h1": False}


def test_harvest_backfillWindowRespected(tmp_path):
    root = tmp_path / "root"
    rows = lambda: [m("good", "s", 0, "user", "old", days_ago=90), m("good", "s", 1, "user", "new", days_ago=10)]
    r = harvest(root, NOW, {"good": (fake(rows, "g"), tmp_path)})
    assert r[0].messages == 1
    assert duckdb.sql(f"select text from read_parquet('{root}/bronze/**/*.parquet')").fetchall() == [("new",)]


def test_harvest_missingSourceSkipped(tmp_path):
    r = harvest(tmp_path / "root", NOW, {"x": (broken, tmp_path / "nope")})
    assert r[0].status == "skipped"


def _flagged(root, name, reader, src):
    r = harvest(root, NOW + 10 * 3600, {name: (reader, src)})
    assert r[0].status == "ok", r[0].error
    return dict(duckdb.sql(f"select role, bool_and(batch) from read_parquet('{root}/bronze/**/*.parquet') group by 1").fetchall())


def test_harvest_flagsCodexBatchSession(tmp_path):
    from agent_memory.readers import codex
    d = tmp_path / "src" / "2026" / "10" / "05"
    d.mkdir(parents=True)
    ts = iso(1)
    lines = [
        {"timestamp": ts, "type": "session_meta", "payload": {"id": "cx", "cwd": "/Users/demo/proj", "timestamp": ts}},
        {"timestamp": ts, "type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "<environment_context>x</environment_context>"}]}},
        {"timestamp": ts, "type": "response_item", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "PKM_BATCH\nsummarise"}]}},
        {"timestamp": ts, "type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": "ok"}]}},
    ]
    (d / "rollout-2026-10-05T08-00-00-cx.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\n")
    assert _flagged(tmp_path / "root", "codex", codex.read_new, tmp_path / "src") == {"user": True, "assistant": True}
