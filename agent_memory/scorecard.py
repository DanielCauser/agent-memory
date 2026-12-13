"""Real-model scorecard for extraction. Runs in a throwaway root; never touches real silver state.

  python -m agent_memory.scorecard fixtures                run tests/fixtures/sessions/*.json (from a checkout)

Match rule (deterministic): an expected item matches a candidate of the same category whose claim
or snippet contains any of its `any` keywords (case-insensitive). Candidates matching nothing are
`invented` (for a fixture expecting none, any candidate is invented).
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

from agent_memory.bronze import Message, write_messages
from agent_memory.extract import extract
from agent_memory.resources import data_text

REPO = Path(__file__).resolve().parent.parent
FIX = REPO / "tests" / "fixtures"


def _silver(root: Path) -> list[dict]:
    out = []
    for f in sorted((root / "silver").glob("*.jsonl")) if (root / "silver").exists() else []:
        out += [json.loads(x) for x in f.read_text().splitlines() if x]
    return out


_SOFT = {"correction", "preference"}


def _hit(c: dict, exp: dict, soft: bool = False) -> bool:
    """Keyword match; with soft=True a correction/preference swap also counts (fuzzy boundary)."""
    hay = (c["claim"] + " " + c["evidence"]["snippet"]).lower()
    same = c["category"] == exp["category"] or (soft and {c["category"], exp["category"]} <= _SOFT)
    return same and any(k.lower() in hay for k in exp["any"])


def _tmp_root() -> Path:
    root = Path(tempfile.mkdtemp(prefix="pkm-score-"))
    (root / "config.toml").write_text(data_text("config.template.toml"))
    return root


def fixture_rows(fx: dict) -> list[Message]:
    return [Message(fx["harness"], fx["session_id"], fx["project_dir"], "2026-11-10T10:00:00Z",
                    "2026-11-10T10:00:%02dZ" % i, i, m["role"], m["text"], tool_name=m.get("tool_name"))
            for i, m in enumerate(fx["messages"])]


def run_fixtures() -> int:
    root = _tmp_root()
    fixtures = [json.loads(p.read_text()) for p in sorted((FIX / "sessions").glob("*.json"))]
    for fx in fixtures:
        write_messages(fixture_rows(fx), root)
    t0 = time.time()
    row = extract(root)
    total = time.time() - t0
    cands = _silver(root)
    stats = [json.loads(x) for x in (root / ".state" / "extract-stats.jsonl").read_text().splitlines()]
    secs = {s["key"].split(":", 1)[1]: s for s in stats}
    matches = misses = invented = unparse = lenient = 0
    print(f"run status={row.status} sessions={row.sessions} total={total:.0f}s ({total / max(len(fixtures), 1):.1f}s/session)")
    print(f"{'fixture':38} {'expect':>6} {'match':>5} {'miss':>4} {'inv':>3} {'unp':>3} {'secs':>5}")
    for fx in fixtures:
        mine = [c for c in cands if c["evidence"]["session_id"] == fx["session_id"]]
        exps = fx["_expect"]["candidates"]
        used: set[str] = set()
        m = 0
        for e in exps:
            hit = next((c for c in mine if c["id"] not in used and _hit(c, e)), None)
            if hit:
                used.add(hit["id"])
                m += 1
        soft_used: set[str] = set()
        soft_m = 0
        for e in exps:
            hit = next((c for c in mine if c["id"] not in soft_used and _hit(c, e, soft=True)), None)
            if hit:
                soft_used.add(hit["id"])
                soft_m += 1
        lenient += soft_m
        inv = [c for c in mine if c["id"] not in used]
        st = secs.get(fx["session_id"], {})
        matches += m
        misses += len(exps) - m
        invented += len(inv)
        unparse += st.get("unparseable", 0)
        print(f"{fx['session_id'][3:30]:38} {len(exps):>6} {m:>5} {len(exps) - m:>4} {len(inv):>3} {st.get('unparseable', 0):>3} {st.get('seconds', 0):>5}")
        for c in inv:
            print(f"    INVENTED [{c['category']}] {c['claim']}")
        if len(exps) - m:
            for c in mine:
                print(f"    got [{c['category']}] {c['claim']}")
    print(f"TOTAL expected={sum(len(f['_expect']['candidates']) for f in fixtures)} strict_matches={matches} lenient_matches(correction<->preference)={lenient} misses={misses} invented={invented} unparseable={unparse}")
    shutil.rmtree(root, ignore_errors=True)
    return 0


if __name__ == "__main__":
    if sys.argv[1:2] == ["fixtures"]:
        raise SystemExit(run_fixtures())
    print(__doc__)
    raise SystemExit(2)
