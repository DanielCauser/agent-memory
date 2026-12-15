import re
import shlex

import pytest
import yaml

from agent_memory.pkm import main
from tests.test_recall import note

KEYS = {"path", "title", "description", "category", "tags", "triggers", "updated"}
FOOTER = re.compile(r"page (\d+) of (\d+) \((\d+) matches\)")


def run(root, *args, capsys):
    rc = main(["--root", str(root), *args])
    cap = capsys.readouterr()
    return rc, cap.out, cap.err


def split(out):
    """(parsed blocks, footer line) of one recall page."""
    body, footer = out.rstrip("\n").rsplit("\n\n", 1)
    return yaml.safe_load(body), footer


def many(gold, n=30, query_trigger="foo", **extra):
    for i in range(n):
        note(gold, f"info/n{i:02d}.md", f"Note {i}", "Body text.", category="info",
             triggers=f"[{query_trigger}]", description=f"Description number {i} " + "word " * 12,
             updated=f"2026-{10 + i // 28:02d}-{i % 28 + 1:02d}", **extra)


def all_pages(root, query, capsys):
    pages, page = [], 1
    while True:
        rc, out, _ = run(root, "recall", query, "--page", str(page), capsys=capsys)
        assert rc == 0
        if out.startswith("no matches on page"):
            return pages
        pages.append(out)
        page += 1


def test_recall_blocksParseAsYamlAndHaveNoBody(pkm_root, capsys):
    note(pkm_root / "gold", "info/a.md", "Alpha", "Intro.\n\nSECRET BODY text here.", category="info",
         triggers="[foo]", tags="[x, y]", sources="[s1]", status="active", updated="2026-11-15",
         description="Short summary")
    rc, out, _ = run(pkm_root, "recall", "foo", capsys=capsys)
    blocks, footer = split(out)
    assert rc == 0 and len(blocks) == 1
    assert set(blocks[0]) <= KEYS and blocks[0]["path"] == "info/a.md" and blocks[0]["title"] == "Alpha"
    assert blocks[0]["tags"] == ["x", "y"] and blocks[0]["triggers"] == ["foo"]
    assert "SECRET" not in out and "sources" not in out
    assert footer == "page 1 of 1 (1 matches)"


def test_recall_missingDescriptionFallsBackToFirstBodySentence(pkm_root, capsys):
    note(pkm_root / "gold", "info/a.md", "Alpha", "First sentence. Second sentence.", category="info",
         triggers="[foo]")
    blocks, _ = split(run(pkm_root, "recall", "foo", capsys=capsys)[1])
    assert blocks[0]["description"] == "First sentence."


def test_recall_emptyKeysAreLeftOut(pkm_root, capsys):
    note(pkm_root / "gold", "info/a.md", "Alpha", "", category="info", triggers="[foo]")
    blocks, _ = split(run(pkm_root, "recall", "foo", capsys=capsys)[1])
    assert "tags" not in blocks[0] and "updated" not in blocks[0]


def test_recall_trickyTitleAndDescriptionStillParse(pkm_root, capsys):
    note(pkm_root / "gold", "info/a.md", 'Colon: here, "quoted" # hash', "Body.", category="info",
         triggers="[foo]", description='"line one\\nline two: x"')
    blocks, _ = split(run(pkm_root, "recall", "foo", capsys=capsys)[1])
    assert blocks[0]["title"] == 'Colon: here, "quoted" # hash'
    assert blocks[0]["description"] == "line one line two: x"


def test_recall_pagesStayInBudgetInRankOrder(pkm_root, capsys):
    many(pkm_root / "gold")
    pages = all_pages(pkm_root, "foo", capsys)
    assert len(pages) > 1
    paths = []
    for p in pages:
        body = p.rstrip("\n").rsplit("\n\n", 1)[0] + "\n"
        assert len(body) <= 1500
        paths += [b["path"] for b in yaml.safe_load(body)]
    assert paths == [f"info/n{i:02d}.md" for i in range(29, -1, -1)]  # newest first, no gaps, no repeats


def test_recall_shortNotesPackMoreThanLongOnes(pkm_root, capsys):
    gold = pkm_root / "gold"
    for i in range(20):
        note(gold, f"info/s{i:02d}.md", f"S{i}", "b", category="info", triggers="[foo]", description="d")
    short = len(split(run(pkm_root, "recall", "foo", capsys=capsys)[1])[0])
    for i in range(20):
        note(gold, f"info/s{i:02d}.md", f"S{i}", "b", category="info", triggers="[foo]", description="long " * 40)
    long = len(split(run(pkm_root, "recall", "foo", capsys=capsys)[1])[0])
    assert short > long >= 1


def test_recall_oversizeNoteGetsOwnPageAndPagingContinues(pkm_root, capsys):
    gold = pkm_root / "gold"
    note(gold, "info/big.md", "Big", "b", category="info", triggers="[foo]", description="huge " * 1000,
         updated="2026-12-01")
    for i in range(3):
        note(gold, f"info/s{i}.md", f"S{i}", "b", category="info", triggers="[foo]", description="d",
             updated="2026-11-01")
    _, out1, _ = run(pkm_root, "recall", "foo", capsys=capsys)
    body1, footer1 = out1.rstrip("\n").rsplit("\n\n", 1)
    blocks1 = yaml.safe_load(body1)
    assert len(body1) <= 1500 and [b["path"] for b in blocks1] == ["info/big.md"]
    assert blocks1[0]["description"].endswith("…")
    assert "- next: " in footer1 and footer1.startswith("page 1 of 2 (4 matches)")
    blocks2, footer2 = split(run(pkm_root, "recall", "foo", "--page", "2", capsys=capsys)[1])
    assert len(blocks2) == 3 and footer2 == "page 2 of 2 (4 matches)"


def test_recall_footerFirstMiddleLastAndNoNextOnLast(pkm_root, capsys):
    many(pkm_root / "gold", n=40)
    pages = all_pages(pkm_root, "foo", capsys)
    total = len(pages)
    assert total >= 3
    for i, p in enumerate(pages, 1):
        footer = p.rstrip("\n").rsplit("\n\n", 1)[1]
        m = FOOTER.match(footer)
        assert m and (int(m[1]), int(m[2]), int(m[3])) == (i, total, 40)
        assert ("- next: " in footer) == (i < total)
    assert footer == f"page {total} of {total} (40 matches)"


def test_recall_nextCommandRoundTrips(pkm_root, capsys):
    many(pkm_root / "gold", query_trigger="cache")
    note(pkm_root / "gold", "info/p.md", "Private", "b", category="info", triggers="[cache]", scope="personal",
         updated="2026-12-31")
    query = 'deploy\'s "cache" fix'
    rc, out, _ = run(pkm_root, "recall", query, "--personal", capsys=capsys)
    footer = out.rstrip("\n").rsplit("\n\n", 1)[1]
    argv = shlex.split(footer.split("- next: ", 1)[1])
    assert argv[0] == "pkm" and argv[argv.index("recall") + 1] == query
    assert "--personal" in argv and argv[argv.index("--root") + 1] == str(pkm_root)
    rc2, out2, _ = (lambda r: (r[0], r[1], r[2]))(run(pkm_root, *argv[3:], capsys=capsys))
    assert rc2 == 0 and out2.rstrip("\n").rsplit("\n\n", 1)[1].startswith("page 2 of")


def test_recall_noPersonalFlagMeansNoneInNextCommand(pkm_root, capsys):
    many(pkm_root / "gold")
    footer = run(pkm_root, "recall", "foo", capsys=capsys)[1].rstrip("\n").rsplit("\n\n", 1)[1]
    assert "--personal" not in footer and "--page 2" in footer


def test_recall_pagePastEndMessageAndPageZero(pkm_root, capsys):
    many(pkm_root / "gold")
    total = len(all_pages(pkm_root, "foo", capsys))
    rc, out, _ = run(pkm_root, "recall", "foo", "--page", str(total + 1), capsys=capsys)
    assert rc == 0 and out == f"no matches on page {total + 1} ({total} pages, 30 matches)\n"
    with pytest.raises(SystemExit) as e:
        main(["--root", str(pkm_root), "recall", "foo", "--page", "0"])
    assert e.value.code == 2


def test_recall_noMatchesPrintsNothing(pkm_root, capsys):
    many(pkm_root / "gold", n=2)
    assert run(pkm_root, "recall", "zzzz", capsys=capsys)[:2] == (0, "")
    assert run(pkm_root, "recall", "zzzz", "--page", "3", capsys=capsys)[:2] == (0, "")


def test_recall_logsPageAndShownNotes(pkm_root, capsys):
    import json
    many(pkm_root / "gold")
    (pkm_root / "config.toml").write_text("")
    run(pkm_root, "recall", "foo", "--page", "2", capsys=capsys)
    rec = json.loads((pkm_root / ".state" / "usage.jsonl").read_text().splitlines()[0])
    assert rec["cmd"] == "recall" and rec["page"] == 2 and rec["notes"] and rec["notes"][0].startswith("info/")


def test_recall_noteWithHugeTriggerListStillWithinBudget(pkm_root, capsys):
    triggers = ", ".join(f"trigger-number-{i}" for i in range(150))
    note(pkm_root / "gold", "info/a.md", "Alpha", "b", category="info", triggers=f"[foo, {triggers}]",
         tags=f"[{triggers}]", description="d")
    out = run(pkm_root, "recall", "foo", capsys=capsys)[1]
    body, footer = out.rstrip("\n").rsplit("\n\n", 1)
    assert len(body) + 1 <= 1500
    assert yaml.safe_load(body)[0]["path"] == "info/a.md"
    assert footer == "page 1 of 1 (1 matches)"


def test_recall_nextCommandForQueryStartingWithDash(pkm_root, capsys):
    many(pkm_root / "gold", query_trigger="cache")
    rc, out, _ = run(pkm_root, "recall", "--", "-cache", capsys=capsys)
    footer = out.rstrip("\n").rsplit("\n\n", 1)[1]
    argv = shlex.split(footer.split("- next: ", 1)[1])
    assert argv[argv.index("--") + 1] == "-cache" and argv.index("--page") < argv.index("--")
    rc2, out2, _ = run(pkm_root, *argv[3:], capsys=capsys)
    assert rc2 == 0 and out2.rstrip("\n").rsplit("\n\n", 1)[1].startswith("page 2 of")
