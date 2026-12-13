import duckdb
from agent_memory.bronze import Message, write_messages
from agent_memory.cursor import Cursor


def msg(h="claude", ts="2026-10-05T10:00:00Z", **kw):
    base = dict(harness=h, session_id="s1", project_dir="/p", started_at=ts, ts=ts, seq=0,
                role="user", text="hi", source_path="/x")
    base.update(kw)
    return Message(**base)


def test_write_partitionsByHarnessAndMonth(tmp_path):
    write_messages([msg("claude"), msg("pi", ts="2026-11-01T00:00:00Z")], tmp_path)
    assert list((tmp_path / "bronze/harness=claude/month=2026-10").glob("*.parquet"))
    assert list((tmp_path / "bronze/harness=pi/month=2026-11").glob("*.parquet"))


def test_write_truncatesToolOutput(tmp_path):
    write_messages([msg(tool_output="x" * 5000)], tmp_path)
    n = duckdb.sql(f"select length(tool_output) from read_parquet('{tmp_path}/bronze/**/*.parquet')").fetchall()[0][0]
    assert n == 2000


def test_cursor_roundtrip(tmp_path):
    c = Cursor(tmp_path)
    assert c.get("k") == {}
    c.set("k", {"offset": 5})
    assert Cursor(tmp_path).get("k") == {"offset": 5}


def test_duckdbReadsAllPartitions(tmp_path):
    write_messages([msg("claude"), msg("claude"), msg("pi")], tmp_path)
    rows = duckdb.sql(
        f"SELECT harness, count(*) FROM read_parquet('{tmp_path}/bronze/**/*.parquet', hive_partitioning=true) GROUP BY 1 ORDER BY 1"
    ).fetchall()
    assert rows == [("claude", 2), ("pi", 1)]
