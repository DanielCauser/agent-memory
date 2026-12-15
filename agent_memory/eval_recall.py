"""Retrieval-quality eval for `pkm recall`.

Runs every case in a TOML fixture through the same ranking `pkm recall` uses (agent_memory.recall.rank),
without logging usage, and scores hit@k, recall@k, precision@k and MRR.

    .venv/bin/python -m agent_memory.eval_recall                     # report to stdout
    .venv/bin/python -m agent_memory.eval_recall --save run.json     # also keep per-case results
    .venv/bin/python -m agent_memory.eval_recall --compare run.json  # show cases that got better/worse

Fixture format (eval/recall_cases.toml):

    [[case]]
    query = "integration train multiple releases"
    expect = ["projects/2026-11-24_train-multi-release.md"]   # paths relative to gold/
    source = "usage"            # usage = a real recall query; history = a real typed prompt
    personal = false            # optional
    gap = "why nothing exists"  # optional: case documents a coverage gap; scored separately
"""
from __future__ import annotations

import argparse
import json
import tomllib
from pathlib import Path

from agent_memory.config import load_config
from agent_memory.notes import load_notes
from agent_memory.recall import rank

DEFAULT_CASES = Path("eval/recall_cases.toml")


def load_cases(path: Path) -> list[dict]:
    return tomllib.loads(path.read_text())["case"]


def score_case(case: dict, gold: Path, k: int) -> dict:
    ranked = [n.rel for _, n in rank(case["query"], gold, case.get("personal", False))]
    top = ranked[:k]
    expect = case.get("expect", [])
    found = [e for e in expect if e in top]
    first = next((i + 1 for i, rel in enumerate(ranked) if rel in expect), None)
    return {
        "query": case["query"],
        "source": case.get("source", ""),
        "gap": case.get("gap"),
        "expect": expect,
        "top": top,
        "hit": bool(found),
        "recall": len(found) / len(expect) if expect else None,
        "precision": len(found) / len(top) if top and expect else (0.0 if expect else None),
        "rr": 1 / first if first and first <= k else 0.0,
        "first_rank": first,  # rank anywhere in the list, not just top k: "almost made it"
    }


def _mean(xs: list[float]) -> float:
    return sum(xs) / len(xs) if xs else 0.0


def summarise(results: list[dict]) -> dict:
    scored = [r for r in results if r["expect"]]
    return {
        "cases": len(scored),
        "hit": _mean([float(r["hit"]) for r in scored]),
        "recall": _mean([r["recall"] for r in scored]),
        "precision": _mean([r["precision"] for r in scored]),
        "mrr": _mean([r["rr"] for r in scored]),
    }


def stale_labels(cases: list[dict], gold: Path) -> list[str]:
    active = {n.rel for n in load_notes(gold, personal=True)}
    return sorted({e for c in cases for e in c.get("expect", []) if e not in active})


def report(results: list[dict], cases: list[dict], gold: Path, k: int, previous: dict | None = None) -> str:
    s = summarise(results)
    out = [f"# pkm recall eval (k={k})", "",
           f"- cases scored: {s['cases']} (plus {sum(1 for r in results if not r['expect'])} coverage-gap cases)",
           f"- hit@{k}: {s['hit']:.2f}",
           f"- recall@{k}: {s['recall']:.2f}",
           f"- precision@{k}: {s['precision']:.2f}",
           f"- MRR: {s['mrr']:.2f}"]
    if previous:
        p = previous["summary"]
        out.append(f"- vs previous: hit {s['hit'] - p['hit']:+.2f}, recall {s['recall'] - p['recall']:+.2f}, "
                   f"precision {s['precision'] - p['precision']:+.2f}, MRR {s['mrr'] - p['mrr']:+.2f}")
    for src in sorted({r["source"] for r in results}):
        ss = summarise([r for r in results if r["source"] == src])
        out.append(f"- source={src or '?'}: {ss['cases']} cases, hit {ss['hit']:.2f}, MRR {ss['mrr']:.2f}")

    out += ["", "## Misses (no expected note in the top k)", ""]
    misses = [r for r in results if r["expect"] and not r["hit"]]
    for r in misses:
        near = f"best expected at rank {r['first_rank']}" if r["first_rank"] else "expected note never matched"
        out.append(f"- `{r['query']}`: {near}; expected {', '.join(r['expect'])}; got {', '.join(r['top']) or 'nothing'}")
    if not misses:
        out.append("- none")

    out += ["", "## Partial (some expected notes missing from the top k)", ""]
    partial = [r for r in results if r["hit"] and r["recall"] < 1]
    for r in partial:
        missing = [e for e in r["expect"] if e not in r["top"]]
        out.append(f"- `{r['query']}`: missing {', '.join(missing)}")
    if not partial:
        out.append("- none")

    out += ["", "## Coverage gaps (no note should exist for these today)", ""]
    for r in [r for r in results if not r["expect"]]:
        out.append(f"- `{r['query']}`: {r['gap'] or 'no reason given'}; recall returned {', '.join(r['top']) or 'nothing'}")

    if previous:
        before = {r["query"]: r for r in previous["results"]}
        changed = [(before[r["query"]]["rr"], r) for r in results if r["query"] in before and before[r["query"]]["rr"] != r["rr"]]
        out += ["", "## Changed since previous run", ""]
        out += [f"- `{r['query']}`: RR {old:.2f} -> {r['rr']:.2f}" for old, r in changed] or ["- none"]

    stale = stale_labels(cases, gold)
    out += ["", "## Stale labels (expected note is missing or archived)", ""]
    out += [f"- {e}" for e in stale] or ["- none"]

    expected = {e for c in cases for e in c.get("expect", [])}
    untested = sorted(n.rel for n in load_notes(gold) if n.rel not in expected)
    out += ["", f"## Notes with no eval case ({len(untested)})", ""]
    out += [f"- {rel}" for rel in untested] or ["- none"]
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="eval_recall")
    ap.add_argument("--cases", type=Path, default=None)
    ap.add_argument("-k", type=int, default=5, help="cut-off: how many top-ranked notes count as returned (a recall page holds as many as fit its character budget)")
    ap.add_argument("--save", type=Path, help="write summary + per-case results as JSON")
    ap.add_argument("--compare", type=Path, help="previous --save output to diff against")
    args = ap.parse_args(argv)
    root = load_config().root
    gold = root / "gold"
    cases = load_cases(args.cases or root / DEFAULT_CASES)
    results = [score_case(c, gold, args.k) for c in cases]
    previous = json.loads(args.compare.read_text()) if args.compare else None
    print(report(results, cases, gold, args.k, previous), end="")
    if args.save:
        args.save.write_text(json.dumps({"k": args.k, "summary": summarise(results), "results": results}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
