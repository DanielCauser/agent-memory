import os
import textwrap
from pathlib import Path

import pytest

from agent_memory import okf
from agent_memory.notes import load_notes, recency
from agent_memory.pkm import main
from agent_memory.recall import recall

OKF_NOTE = textwrap.dedent("""\
    ---
    type: Correction
    title: Use UTC for timestamps
    description: Store every timestamp in UTC.
    tags: [timezone]
    applies_to: [my-repo]
    triggers: [timezone, utc]
    scope: work
    slug: use-utc
    category: correction
    status: stable
    generated: {by: agent-memory/merge-sonnet, at: "2026-12-01T09:00:00Z"}
    sources: [{id: c-1a2b3c, resource: "silver/2026-12-01.jsonl"}]
    ---
    # Use UTC for timestamps

    Store every timestamp in UTC.

    **Why:** local zones drift.

    **How to apply:** convert at the edge.
    """)


def make_vault(tmp_path: Path, text: str = OKF_NOTE, rel: str = "corrections/use-utc.md") -> Path:
    gold = tmp_path / "gold"
    p = gold / rel
    p.parent.mkdir(parents=True)
    p.write_text(text)
    okf.write_index(gold)
    return gold


def test_checkBundle_conformantVault(tmp_path):
    gold = make_vault(tmp_path)
    okf.append_log(gold, "2026-12-01", ["* **Creation**: Added use-utc."])
    assert okf.check_bundle(gold) == []


def test_checkBundle_flagsMissingType(tmp_path):
    gold = make_vault(tmp_path, OKF_NOTE.replace("type: Correction\n", ""))
    assert any(e.startswith("corrections/use-utc.md:") and "type" in e for e in okf.check_bundle(gold))


def test_checkBundle_flagsTypeFolderMismatch(tmp_path):
    gold = make_vault(tmp_path, rel="info/use-utc.md")
    assert any(e.startswith("info/use-utc.md:") and "Info" in e for e in okf.check_bundle(gold))


def test_checkBundle_flagsDateOnlyGeneratedAt(tmp_path):
    gold = make_vault(tmp_path, OKF_NOTE.replace("2026-12-01T09:00:00Z", "2026-12-01"))
    assert any("generated.at" in e for e in okf.check_bundle(gold))


def test_checkBundle_flagsVerifiedWithoutOffset(tmp_path):
    text = OKF_NOTE.replace("sources:", "verified: [{by: 'human:me', at: '2026-12-02T10:00:00'}]\nsources:")
    assert any("verified" in e for e in okf.check_bundle(make_vault(tmp_path, text)))


def test_checkBundle_acceptsUnquotedTimestampAndOffset(tmp_path):
    text = OKF_NOTE.replace('"2026-12-01T09:00:00Z"', "2026-12-01T09:00:00+02:00")
    assert okf.check_bundle(make_vault(tmp_path, text)) == []


def test_checkBundle_flagsMissingOkfVersion(tmp_path):
    gold = make_vault(tmp_path)
    (gold / "index.md").write_text("---\ntitle: x\n---\n# Corrections\n")
    assert any(e.startswith("index.md:") and "okf_version" in e for e in okf.check_bundle(gold))


def test_checkBundle_flagsLogOrderAndSkipsExcluded(tmp_path):
    gold = make_vault(tmp_path)
    (gold / "log.md").write_text("# Log\n\n## 2026-01-01\n* a\n\n## 2026-02-01\n* b\n")
    (gold / "archive").mkdir()
    (gold / "archive" / "x.md").write_text("no frontmatter")
    (gold / "_dashboards").mkdir()
    (gold / "_dashboards" / "y.md").write_text("no frontmatter")
    errs = okf.check_bundle(gold)
    assert len(errs) == 1 and errs[0].startswith("log.md:")


def test_wikilinksToMd_knownAndUnknown(tmp_path):
    gold = make_vault(tmp_path)
    out = okf.wikilinks_to_md("See [[use-utc]] and [[use-utc|zones]] but not [[nope]].", gold)
    assert out == ("See [Use UTC for timestamps](/corrections/use-utc.md) and "
                   "[Use UTC for timestamps](/corrections/use-utc.md) but not nope.")


def test_appendLog_newestFirst(tmp_path):
    gold = tmp_path / "gold"
    gold.mkdir()
    okf.append_log(gold, "2026-12-01", ["* **Update**: one"])
    okf.append_log(gold, "2026-12-02", ["* **Update**: two"])
    okf.append_log(gold, "2026-12-02", ["* **Update**: three"])
    text = (gold / "log.md").read_text()
    assert text.index("## 2026-12-02") < text.index("## 2026-12-01")
    assert text.count("## 2026-12-02") == 1
    assert text.index("two") < text.index("three") < text.index("## 2026-12-01")


def test_writeIndex_activeNotesOnly(tmp_path):
    gold = make_vault(tmp_path)
    (gold / "corrections" / "old.md").write_text(OKF_NOTE.replace("stable", "deprecated").replace("use-utc", "old"))
    okf.write_index(gold)
    text = (gold / "index.md").read_text()
    assert 'okf_version: ' in text and "# Corrections" in text
    assert "* [Use UTC for timestamps](/corrections/use-utc.md) - Store every timestamp in UTC." in text
    assert "old.md" not in text and "# Info" not in text
    assert okf.parse_front(text)["okf_version"] == "0.3"


def test_nowIso_format():
    import re
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", okf.now_iso())


def test_parseFront_raisesOnMissing():
    with pytest.raises(ValueError):
        okf.parse_front("# no front")


def test_loadNotes_okfFormat(tmp_path):
    gold = make_vault(tmp_path)
    (gold / "corrections" / "old.md").write_text(OKF_NOTE.replace("stable", "deprecated"))
    notes = load_notes(gold)
    assert [n.rel for n in notes] == ["corrections/use-utc.md"]
    assert notes[0].title == "Use UTC for timestamps"
    assert notes[0].description == "Store every timestamp in UTC."


def test_recall_matchesTagsAndLegacyAppliesTo(tmp_path):
    gold = make_vault(tmp_path)
    assert "use-utc.md" in recall("timezone", gold)
    other = OKF_NOTE.replace("tags: [timezone]", "tags: [alpha]").replace("applies_to: [my-repo]", "applies_to: [zebra]")
    (gold / "info").mkdir()
    (gold / "info" / "z.md").write_text(other.replace("Correction", "Info").replace("triggers: [timezone, utc]", "triggers: []"))
    assert "info/z.md" in recall("alpha", gold)
    assert "info/z.md" in recall("zebra", gold)


def test_recall_skipsDeprecated(tmp_path):
    gold = make_vault(tmp_path, OKF_NOTE.replace("stable", "deprecated"))
    assert recall("timezone", gold) == ""


def test_recency_prefersGeneratedAt(tmp_path):
    gold = make_vault(tmp_path, OKF_NOTE.replace("status: stable", "status: stable\nupdated: 2020-01-01"))
    n = load_notes(gold)[0]
    from datetime import date
    assert recency(n) == date(2026, 12, 1).toordinal()
    legacy = make_vault(tmp_path / "b", "---\ncategory: info\nupdated: 2020-01-01\n---\n# L\n\nb.\n", "info/l.md")
    assert recency(load_notes(legacy)[0]) == date(2020, 1, 1).toordinal()


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root ignores chmod")
def test_recall_readOnlyVault_stillPrints(tmp_path, capsys):
    gold = make_vault(tmp_path, OKF_NOTE.replace("timezone", "git"))
    state = tmp_path / ".state"
    state.mkdir()
    state.chmod(0o500)
    try:
        assert main(["--root", str(tmp_path), "recall", "git"]) == 0
    finally:
        state.chmod(0o700)
    assert "use-utc.md" in capsys.readouterr().out


def test_appendLog_backfilledDayKeepsOrder(tmp_path):
    gold = tmp_path / "gold"
    gold.mkdir()
    okf.append_log(gold, "2026-01-02", ["* **Update**: a"])
    okf.append_log(gold, "2026-01-03", ["* **Update**: b"])
    okf.append_log(gold, "2026-01-02", ["* **Update**: c"])
    okf.append_log(gold, "2026-01-01", ["* **Update**: d"])
    text = (gold / "log.md").read_text()
    heads = [ln for ln in text.splitlines() if ln.startswith("## ")]
    assert heads == ["## 2026-01-03", "## 2026-01-02", "## 2026-01-01"]
    sec = text.split("## 2026-01-02")[1].split("## 2026-01-01")[0]
    assert "a" in sec and "c" in sec
    assert okf._check_log(text) == []
