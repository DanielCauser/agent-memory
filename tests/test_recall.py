import json
from pathlib import Path

from agent_memory.recall import recall


def note(gold: Path, rel: str, title: str, body: str = "Body sentence. More text.", **fm) -> Path:
    p = gold / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    lines = ["---"] + [f"{k}: {v}" for k, v in fm.items()] + ["---", f"# {title}", "", body, ""]
    p.write_text("\n".join(lines))
    return p


def test_recall_triggerMatchRanksFirst(tmp_path):
    gold = tmp_path / "gold"
    note(gold, "info/a.md", "Body only", "Mentions timezone in the body.", category="info", status="active")
    note(gold, "corrections/b.md", "Trigger", "Use local zone.", category="correction", status="active",
         triggers='["timezone"]')
    out = recall("timezone", gold)
    assert out.index("Trigger - Use local zone.") < out.index("Body only")
    assert "(corrections/b.md)" in out


def test_recall_cappedAtFiveNotesAndChars(tmp_path):
    gold = tmp_path / "gold"
    for i in range(8):
        note(gold, f"info/n{i}.md", f"Note {i}", "Sentence. " + "x" * 400, category="info", triggers="[foo]")
    out = recall("foo", gold)
    assert out.count("(info/n") == 5
    assert len(out) <= 1500
    assert len(recall("foo", gold, max_chars=300)) <= 300


def test_recall_excludesSupersededAndArchived(tmp_path):
    gold = tmp_path / "gold"
    note(gold, "info/old.md", "Old", category="info", status="superseded", triggers="[foo]")
    note(gold, "projects/archive/arch.md", "Arch", category="project", triggers="[foo]")
    note(gold, "info/live.md", "Live", category="info", status="active", triggers="[foo]")
    out = recall("foo", gold)
    assert "Live" in out and "Old" not in out and "Arch" not in out


def test_recall_personalHiddenByDefault(tmp_path):
    gold = tmp_path / "gold"
    note(gold, "info/p.md", "Private", category="info", scope="personal", triggers="[foo]")
    assert recall("foo", gold) == ""
    assert "Private" in recall("foo", gold, personal=True)


def test_recall_noMatch_emptyString(tmp_path):
    gold = tmp_path / "gold"
    note(gold, "info/a.md", "A", category="info", triggers="[foo]")
    assert recall("zzzz", gold) == ""
    assert recall("foo", tmp_path / "missing") == ""


def test_recall_logsUsage(tmp_path, monkeypatch):
    gold = tmp_path / "gold"
    note(gold, "info/a.md", "A", category="info", triggers="[foo]")
    (tmp_path / "config.toml").write_text("")
    monkeypatch.setenv("PKM_HARNESS", "claude")
    recall("foo", gold)
    monkeypatch.delenv("PKM_HARNESS")
    recall("foo", gold)
    lines = [json.loads(x) for x in (tmp_path / ".state" / "usage.jsonl").read_text().splitlines()]
    assert lines[0]["harness"] == "claude" and lines[1]["harness"] == "unknown"
    assert lines[0]["query"] == "foo" and lines[0]["notes"] == ["info/a.md"]
    assert {"ts", "cwd"} <= set(lines[0])


def test_recall_excludesDoneAndArchiveDir(tmp_path):
    gold = tmp_path / "gold"
    note(gold, "projects/archive/arch.md", "Arch", category="project", status="in-progress", triggers="[foo]")
    for st in ("done", "archived", "complete", "completed"):
        note(gold, f"projects/{st}.md", f"Is {st}", category="project", status=st, triggers="[foo]")
    note(gold, "projects/live.md", "Live", category="project", status="in-progress", triggers="[foo]")
    out = recall("foo", gold)
    assert "Live" in out and "Arch" not in out and "Is " not in out


def test_recall_naturalLanguageCategoryWord(tmp_path):
    gold = tmp_path / "gold"
    note(gold, "projects/p.md", "Some work", "Doing it.", category="project", status="in-progress")
    note(gold, "info/i.md", "Unrelated", "Nothing.", category="info", status="active")
    out = recall("what projects am I working on", gold)
    assert "Some work" in out and "Unrelated" not in out


def test_recall_partialQueryStillHitsTrigger(tmp_path):
    gold = tmp_path / "gold"
    note(gold, "info/a.md", "Cache gotchas", "Install stuff.", category="info", triggers='["cache"]')
    assert "Cache gotchas" in recall("clear cache", gold)


def test_render_noPartialHeaderAndGreedy(tmp_path):
    gold = tmp_path / "gold"
    for i in range(12):
        note(gold, f"info/n{i:02d}.md", f"Title number {i}", "Desc here. " + "z" * 200, category="info", triggers="[foo]")
    out = recall("foo", gold, max_notes=12, max_chars=400)
    assert len(out) <= 400
    heads = [b.splitlines()[0] for b in out.split("\n\n")]
    assert all(h.startswith("Title number") and h.endswith(".md)") for h in heads)


def test_render_shortFirstNoteLeavesBudgetForSecond(tmp_path):
    from agent_memory.notes import Note, render
    a = Note("a.md", "A", "d.", "short", {})
    b = Note("b.md", "B", "d.", "word " * 100, {})
    out = render([a, b], 300)
    assert len(out) <= 300
    assert out.count("\n\n") == 1
    assert "short" in out and out.rstrip().endswith("…")
    assert len(out) > 250


def test_render_longFirstBodyDoesNotCrowdOutLaterHeads(tmp_path):
    from agent_memory.notes import Note, render
    long = Note("projects/a.md", "Alpha", "desc a.", "\n".join(f"body line number {i}" for i in range(100)), {})
    rest = [Note(f"projects/{c}.md", c.upper(), "desc.", "one line", {}) for c in "bcde"]
    out = render([long, *rest], 1500)
    assert len(out) <= 1500
    heads = [b.splitlines()[0] for b in out.split("\n\n")]
    assert heads == [f"{n.title} - {n.description} ({n.rel})" for n in [long, *rest]]
    assert "body line number 0" in out  # leftover budget still goes to bodies, rank order


def test_recall_tiesNewestFirst(tmp_path):
    gold = tmp_path / "gold"
    note(gold, "info/a.md", "Aaa old", category="info", triggers="[foo]", updated="2026-08-01")
    note(gold, "info/b.md", "Bbb iso", category="info", triggers="[foo]", updated="'2026-11-08T12:59:19Z'")
    note(gold, "info/c.md", "Ccc none", category="info", triggers="[foo]")
    note(gold, "info/d.md", "Ddd date", category="info", triggers="[foo]", updated="2026-11-15")
    out = recall("foo", gold)
    order = [out.index(t) for t in ("Ddd", "Bbb", "Aaa", "Ccc")]
    assert order == sorted(order)


def test_recall_noConfig_logsNothing(tmp_path):
    gold = tmp_path / "gold"
    note(gold, "info/a.md", "A", category="info", triggers="[foo]")
    recall("foo", gold)
    assert not (tmp_path / ".state").exists()


def test_recall_logRecordNamesCmdAndPage(tmp_path):
    gold = tmp_path / "gold"
    note(gold, "info/a.md", "A", category="info", triggers="[foo]")
    (tmp_path / "config.toml").write_text("")
    recall("foo", gold)
    rec = json.loads((tmp_path / ".state" / "usage.jsonl").read_text().splitlines()[0])
    assert rec["cmd"] == "recall" and rec["page"] == 1


def test_recall_unwritableState_stillReturnsOutput(tmp_path):
    gold = tmp_path / "gold"
    note(gold, "info/a.md", "A", category="info", triggers="[foo]")
    (tmp_path / "config.toml").write_text("")
    (tmp_path / ".state").write_text("a file, not a folder")
    assert "A" in recall("foo", gold)
