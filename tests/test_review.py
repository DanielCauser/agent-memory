import json
import subprocess
from datetime import date

from agent_memory.bronze import Message, write_messages
from agent_memory.review import summarise

SINCE = date(2026, 11, 15)


def _jl(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join((r if isinstance(r, str) else json.dumps(r)) + "\n" for r in rows))


def _run(ts, stage, status="ok", harness="all", error=None):
    return {"ts": ts, "stage": stage, "harness": harness, "status": status,
            "sessions": 1, "messages": 2, "error": error}


def _use(ts, harness, query, notes):
    return {"ts": ts, "harness": harness, "cwd": "/x", "query": query, "notes": notes}


def _note(root, rel, extra=""):
    p = root / "gold" / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(f"---\ncategory: info\nscope: work\nstatus: active\nupdated: 2026-11-16\n{extra}---\n# {p.stem}\n\nBody sentence.\n")


def test_summarise_countsRecallsPerHarness(pkm_root):
    _jl(pkm_root / ".state" / "usage.jsonl", [
        _use("2026-11-16T12:00:00+00:00", "claude", "widgets", ["info/a.md"]),
        _use("2026-11-16T12:05:00+00:00", "claude", None, ["info/a.md", "info/b.md"]),
        _use("2026-11-17T12:00:00+00:00", "unknown", "x", []),
    ])
    out = summarise(SINCE, pkm_root)
    assert "claude: 1 recalls, 1 pushes" in out
    assert "unknown: 1 recalls, 0 pushes" in out
    assert "pi and Copilot log as unknown" in out
    assert "info/a.md: 2 recalls" not in out and "info/a.md: 1 recalls, 1 pushes" in out


def test_summarise_listsNeverReturnedNotes(pkm_root):
    _note(pkm_root, "info/a.md", "applies_to: [x]\n")
    _note(pkm_root, "info/b.md")
    _jl(pkm_root / ".state" / "usage.jsonl", [_use("2026-11-16T12:00:00+00:00", "claude", "q", ["info/a.md"])])
    out = summarise(SINCE, pkm_root)
    never = out.split("## Notes never returned")[1].split("##")[0]
    assert "info/b.md" in never and "info/a.md" not in never
    nometa = out.split("## Notes with no applies_to or triggers")[1].split("##")[0]
    assert "info/b.md" in nometa and "info/a.md" not in nometa


def test_summarise_reportsErrors(pkm_root):
    _jl(pkm_root / ".state" / "runs.jsonl", [
        _run("2026-11-16T12:00:00Z", "extract", "error", "pi", "boom failed"),
        _run("2026-11-16T12:01:00Z", "merge", "ok", error="20 candidates carried to next run"),
    ])
    out = summarise(SINCE, pkm_root)
    assert "extract / pi: boom failed" in out
    assert "carried" not in out.split("## Errors")[1].split("##")[0]
    assert "merge: ok 1" in out


def test_summarise_emptyLogs_noCrash(pkm_root):
    out = summarise(SINCE, pkm_root)
    assert "2026-11-15" in out
    assert "no bronze data" in out.lower()
    assert "Questions for review day" in out


def _daily_section(out):
    return out.split("## Days with no daily run")[1].split("\n## ")[0]


def test_summarise_realGapDayFlagged_todayPendingNotMissing(pkm_root):
    _jl(pkm_root / ".state" / "runs.jsonl", [_run("2026-11-16T12:00:00Z", "daily"), _run("2026-11-18T12:00:00Z", "daily")])
    sec = _daily_section(summarise(SINCE, pkm_root, today=date(2026, 11, 19)))
    assert "- 2026-11-17" in sec
    assert "- 2026-11-19" not in sec and "today: daily run pending" in sec


def test_summarise_preJobDaysNotFlagged(pkm_root):
    _jl(pkm_root / ".state" / "runs.jsonl", [_run("2026-11-15T12:00:00Z", "harvest"), _run("2026-11-17T12:00:00Z", "daily")])
    sec = _daily_section(summarise(SINCE, pkm_root, today=date(2026, 11, 18)))
    assert "before first daily run: 2026-11-17" in sec
    assert "- 2026-11-15" not in sec and "- 2026-11-16" not in sec


def test_summarise_noDailyAtAll(pkm_root):
    sec = _daily_section(summarise(SINCE, pkm_root, today=date(2026, 11, 18)))
    assert "no daily run recorded yet" in sec and "- 2026-11-16" not in sec


def test_summarise_pushedButNeverRecalled(pkm_root):
    _note(pkm_root, "info/a.md", "triggers: [x]\n")
    _note(pkm_root, "info/b.md", "triggers: [x]\n")
    _note(pkm_root, "info/c.md", "triggers: [x]\n")
    _jl(pkm_root / ".state" / "usage.jsonl", [
        _use("2026-11-16T12:00:00+00:00", "claude", None, ["info/a.md", "info/b.md"]),
        _use("2026-11-16T12:01:00+00:00", "claude", "q", ["info/b.md"]),
    ])
    out = summarise(SINCE, pkm_root)
    assert "info/a.md: 0 recalls, 1 pushes" in out
    never = out.split("## Notes never returned")[1].split("\n## ")[0]
    assert "info/c.md" in never and "info/a.md" not in never and "info/b.md" not in never
    pushed = out.split("## Notes pushed but never recalled")[1].split("\n## ")[0]
    assert "info/a.md" in pushed and "info/b.md" not in pushed


def _msg(h, sid, ts, batch=False, role="user"):
    return Message(harness=h, session_id=sid, project_dir="/p", started_at=ts, ts=ts, seq=0,
                   role=role, text="hi", source_path="/x", batch=batch)


def test_summarise_bronzeSessionsVsUsage(pkm_root):
    write_messages([
        _msg("claude", "s1", "2026-11-16T12:00:00Z"),
        _msg("claude", "s2", "2026-11-17T12:00:00Z"),
        _msg("claude", "s3", "2026-11-17T13:00:00Z", batch=True),
        _msg("claude", "s0", "2026-11-10T12:00:00Z"),
        _msg("pi", "p1", "2026-11-16T12:00:00Z"),
    ], pkm_root)
    _jl(pkm_root / ".state" / "usage.jsonl", [_use("2026-11-16T12:00:00+00:00", "claude", "q", [])])
    out = summarise(SINCE, pkm_root)
    sec = out.split("## Sessions with a recall")[1].split("\n## ")[0]
    assert "claude: 2 sessions, 2 days with sessions, 1 days with sessions but no recall or push" in sec
    assert "pi, copilot, opencode vs unknown: 1 sessions, 1 days with sessions, 1 days with sessions but no recall or push" in sec
    assert "approximation" in sec.lower()


def test_summarise_bronzeEmptyAndFailure(pkm_root):
    (pkm_root / "bronze" / "harness=claude").mkdir(parents=True)
    assert "no bronze data" in summarise(SINCE, pkm_root)
    d = pkm_root / "bronze" / "harness=claude" / "month=2026-11"
    d.mkdir()
    (d / "bad.parquet").write_text("not parquet")
    assert "bronze query failed:" in summarise(SINCE, pkm_root)


def test_summarise_pipesCleanedEverywhere(pkm_root):
    _jl(pkm_root / ".state" / "runs.jsonl", [_run("2026-11-16T12:00:00Z", "ext|ract", "error", "p|i", "bo|om")])
    _jl(pkm_root / ".state" / "usage.jsonl", [_use("2026-11-16T12:00:00+00:00", "cla|ude", "q", ["info/a|b.md"])])
    assert "|" not in summarise(SINCE, pkm_root)


def test_summarise_noneErrorAndHarness(pkm_root):
    _jl(pkm_root / ".state" / "runs.jsonl", [{"ts": "2026-11-16T12:00:00Z", "stage": "merge", "status": "error"}])
    out = summarise(SINCE, pkm_root)
    assert "merge / unknown: (none)" in out


def test_summarise_malformedLineSkipped_noPipes(pkm_root):
    _jl(pkm_root / ".state" / "runs.jsonl", ["not json", "[1]", _run("2026-11-16T12:00:00Z", "harvest")])
    _jl(pkm_root / ".state" / "merge-rejected.jsonl", ["{bad", {"ts": "2026-11-16T12:00:00Z", "id": "1", "reason": "project-only: a | b", "category": "info", "claim": "c"}])
    _jl(pkm_root / ".state" / "usage.jsonl", ["{bad", _use("2026-11-16T12:00:00+00:00", "claude", "q", [])])
    out = summarise(SINCE, pkm_root)
    assert "harvest: ok 1" in out
    assert "project-only: 1" in out
    assert "|" not in out


def test_summarise_gitHistoryAddedAndSuperseded(pkm_root):
    def g(*a):
        subprocess.run(["git", "-C", str(pkm_root), "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True, capture_output=True)
    g("init", "-q")
    _note(pkm_root, "info/new.md")
    g("add", "-A")
    g("commit", "-q", "-m", "docs(memory): merge 1 candidates")
    out = summarise(date(2020, 1, 1), pkm_root)
    assert "info/new.md" in out.split("## Notes added")[1].split("\n## ")[0]
    _note(pkm_root, "info/new.md", "")
    p = pkm_root / "gold/info/new.md"
    p.write_text(p.read_text().replace("status: active", "status: superseded"))
    g("add", "-A")
    g("commit", "-q", "-m", "docs(memory): supersede")
    out = summarise(date(2020, 1, 1), pkm_root)
    assert "info/new.md" in out.split("## Notes superseded")[1].split("\n## ")[0]


def test_summarise_deprecatedCountedAndBadYamlSkipped(pkm_root):
    def g(*a):
        subprocess.run(["git", "-C", str(pkm_root), "-c", "user.name=t", "-c", "user.email=t@t", *a], check=True, capture_output=True)
    g("init", "-q")
    _note(pkm_root, "info/new.md")
    p = pkm_root / "gold/info/new.md"
    p.write_text(p.read_text().replace("status: active", "status: deprecated"))
    (pkm_root / "gold/info/bad.md").write_text("---\ntitle: [unclosed\n---\nbody\n")
    g("add", "-A")
    g("commit", "-q", "-m", "docs(memory): x")
    out = summarise(date(2020, 1, 1), pkm_root)
    sup = out.split("## Notes superseded")[1].split("\n## ")[0]
    assert "info/new.md" in sup and "info/bad.md" not in sup


def test_summarise_gitSinceDayCommitsIncluded_dayBeforeExcluded(pkm_root):
    import os
    from datetime import timedelta
    since = date.today() - timedelta(days=3)

    def g(*a, when=None):
        env = {**os.environ}
        if when:
            env.update(GIT_AUTHOR_DATE=when, GIT_COMMITTER_DATE=when)
        subprocess.run(["git", "-C", str(pkm_root), "-c", "user.name=t", "-c", "user.email=t@t", *a],
                       check=True, capture_output=True, env=env)
    g("init", "-q")
    _note(pkm_root, "info/before.md")
    g("add", "-A")
    g("commit", "-q", "-m", "m1", when=f"{since - timedelta(days=1)}T00:01:00")
    _note(pkm_root, "info/onday.md")
    g("add", "-A")
    g("commit", "-q", "-m", "m2", when=f"{since}T00:01:00")
    added = summarise(since, pkm_root).split("## Notes added")[1].split("\n## ")[0]
    assert "info/onday.md" in added and "info/before.md" not in added


def test_summarise_firstDailyToday_noCompletedDays(pkm_root):
    _jl(pkm_root / ".state" / "runs.jsonl", [_run("2026-11-18T12:00:00Z", "daily")])
    sec = _daily_section(summarise(SINCE, pkm_root, today=date(2026, 11, 18)))
    assert "no completed days to check yet" in sec and "from 2026-11-18" not in sec


def test_summarise_classifiesByCmdAndCountsShows(pkm_root):
    _note(pkm_root, "info/a.md")
    _jl(pkm_root / ".state" / "usage.jsonl", [
        {**_use("2026-11-16T12:00:00+00:00", "claude", "q", ["info/a.md"]), "cmd": "recall"},
        {**_use("2026-11-16T12:01:00+00:00", "claude", None, ["info/a.md"]), "cmd": "context"},
        {"ts": "2026-11-16T12:02:00+00:00", "harness": "claude", "cwd": "/x", "cmd": "show", "path": "info/a.md"},
        _use("2026-11-16T12:03:00+00:00", "unknown", None, ["info/a.md"]),  # old record: no cmd, no query = push
    ])
    out = summarise(SINCE, pkm_root)
    assert "claude: 1 recalls, 1 pushes, 1 shows" in out
    assert "unknown: 0 recalls, 1 pushes, 0 shows" in out
    assert "info/a.md: 1 recalls, 2 pushes, 1 shows" in out
