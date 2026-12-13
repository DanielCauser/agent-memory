from tests.test_recall import note
from agent_memory.eval_recall import score_case, summarise


def test_scoreCase_metricsAndNoUsageLogged(tmp_path):
    gold = tmp_path / "gold"
    note(gold, "info/a.md", "Alpha", category="info", triggers="[foo]")
    note(gold, "info/b.md", "Beta foo", category="info")
    r = score_case({"query": "foo", "expect": ["info/b.md", "info/missing.md"]}, gold, k=5)
    assert r["top"] == ["info/a.md", "info/b.md"]
    assert r["hit"] and r["rr"] == 0.5 and r["recall"] == 0.5 and r["precision"] == 0.5
    assert not (tmp_path / ".state" / "usage.jsonl").exists()


def test_summarise_skipsGapCases(tmp_path):
    gold = tmp_path / "gold"
    note(gold, "info/a.md", "Alpha", category="info", triggers="[foo]")
    rs = [score_case({"query": "foo", "expect": ["info/a.md"]}, gold, 5),
          score_case({"query": "nothing here", "gap": "no note"}, gold, 5)]
    s = summarise(rs)
    assert s["cases"] == 1 and s["mrr"] == 1.0
