import json
import subprocess
import sys
from pathlib import Path

import pytest

from agent_memory.merge import merge

HERE = Path(__file__).resolve().parent
FAKE = f"{sys.executable} {HERE / 'fake_merge_cmd.py'}"

GOOD_NOTE = """---
slug: no-force-push
category: correction
scope: work
status: active
updated: 2026-11-15
sources: [c1]
applies_to: [git, github]
triggers: ["force push"]
---
# No force-push

Open a pull request instead.
"""


def git(root, *a):
    return subprocess.run(["git", "-C", str(root), *a], capture_output=True, text=True, check=True).stdout


@pytest.fixture
def env(pkm_root, monkeypatch, tmp_path_factory):
    root = pkm_root
    (root / "config.toml").write_text(f'merge_cmd = "{FAKE}"\n')
    (root / "curation-rubric.md").write_text("RUBRIC")
    for d in ("corrections", "preferences", "info", "projects"):
        (root / "gold" / d).mkdir(parents=True)
        (root / "gold" / d / ".gitkeep").write_text("")
    (root / "silver").mkdir()
    (root / ".gitignore").write_text("silver/\n.state/\n")
    git(root, "init", "-q")
    git(root, "config", "user.email", "t@t")
    git(root, "config", "user.name", "t")
    git(root, "add", "-A")
    git(root, "commit", "-qm", "init")
    fake = tmp_path_factory.mktemp("fake")
    monkeypatch.setenv("FAKE_DIR", str(fake))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-should-not-leak")
    return root, fake


def add_candidates(root, *ids):
    with open(root / "silver" / "2026-11-15.jsonl", "a") as fh:
        for i in ids:
            fh.write(json.dumps({"id": i, "category": "correction", "claim": f"claim {i}",
                                 "evidence": {"session_id": "s", "seq_from": 0, "seq_to": 0, "snippet": "x" * 500},
                                 "project": None, "scope": "work", "confidence": 0.8, "harness": "seed",
                                 "created": "2026-11-15T10:00:00Z"}) + "\n")


def plan(fake, write=None, reply="DONE"):
    (fake / "plan.json").write_text(json.dumps({"write": write or {}, "reply": reply}))


def commits(root):
    return git(root, "rev-list", "--count", "HEAD").strip()


def test_merge_validNote_commitsAndRecordsProcessed(env):
    root, fake = env
    add_candidates(root, "c1")
    plan(fake, {"corrections/no-force-push.md": GOOD_NOTE})
    row = merge(root)
    assert row.status == "ok"
    assert commits(root) == "2"
    assert git(root, "log", "-1", "--format=%s").startswith("docs(memory):")
    calls = (fake / "calls.log").read_text()
    assert "PKM_BATCH=1" in calls and "ANTHROPIC_API_KEY=unset" in calls
    assert "x" * 301 not in (fake / "last_prompt.txt").read_text()
    # second run: processed, so no model call
    before = len((fake / "calls.log").read_text().splitlines())
    merge(root)
    assert len((fake / "calls.log").read_text().splitlines()) == before


def test_merge_invalidNote_abortsCommit(env):
    root, fake = env
    add_candidates(root, "c1")
    plan(fake, {"corrections/no-force-push.md": GOOD_NOTE.replace("applies_to: [git, github]\n", "")})
    row = merge(root)
    assert row.status == "error" and "applies_to" in row.error
    assert commits(root) == "1"
    assert not (root / "gold/corrections/no-force-push.md").exists()


def test_merge_badYamlAndFilenameMismatch_abort(env):
    root, fake = env
    add_candidates(root, "c1")
    plan(fake, {"corrections/other-name.md": GOOD_NOTE})
    assert merge(root).status == "error"
    plan(fake, {"corrections/x.md": "---\ncategory: [unclosed\n---\nbody"})
    assert merge(root).status == "error"
    assert commits(root) == "1"


def test_merge_secretInNote_abortsCommit(env):
    root, fake = env
    add_candidates(root, "c1")
    secret = "ghp_" + "a" * 40
    plan(fake, {"corrections/no-force-push.md": GOOD_NOTE + f"\ntoken {secret}\n"})
    row = merge(root)
    assert row.status == "error" and "secret" in row.error
    assert commits(root) == "1"
    assert secret not in (row.error or "")


def test_merge_writesOnlyUnderGold(env, tmp_path):
    root, fake = env
    add_candidates(root, "c1")
    plan(fake, {"corrections/no-force-push.md": GOOD_NOTE, str(root / "pkg" / "evil.py"): "x=1"})
    row = merge(root)
    assert row.status == "error" and "outside" in row.error
    assert not (root / "pkg" / "evil.py").exists()
    assert commits(root) == "1"


def test_merge_noNewCandidates_noModelCall(env):
    root, fake = env
    row = merge(root)
    assert row.status == "ok" and row.sessions == 0
    assert not (fake / "calls.log").exists()


def test_merge_rejectedLoggedWithReason(env):
    root, fake = env
    add_candidates(root, "c1", "c2")
    plan(fake, reply='REJECT: {"id": "c2", "reason": "project-only fact"}\nPROMOTE: {"rule": "Always X", "ids": ["c1"]}\nDONE')
    row = merge(root)
    assert row.status == "ok"
    rej = [json.loads(line) for line in (root / ".state/merge-rejected.jsonl").read_text().splitlines()]
    assert rej[0]["id"] == "c2" and rej[0]["reason"] == "project-only fact"
    assert "Always X" in (root / ".state/promote-proposal.md").read_text()
    assert commits(root) == "1"  # nothing written to gold, nothing committed


def test_merge_sinceFiltersCandidates(env):
    root, fake = env
    add_candidates(root, "c1")
    from datetime import date
    row = merge(root, since=date(2026, 12, 1))
    assert row.sessions == 0 and not (fake / "calls.log").exists()


def processed(root):
    return json.loads((root / ".state" / "cursors.json").read_text())["merge"]["processed"]


def call_count(fake):
    return len((fake / "calls.log").read_text().splitlines())


def test_merge_capTwoBatches_processesFortyLeavesFive(env, monkeypatch):
    root, fake = env
    import agent_memory.merge as m
    real, n = m._run_model, [0]

    def run_with_note(cfg, r, prompt):  # a distinct note per batch so each batch commits
        n[0] += 1
        (r / "gold" / "corrections" / f"note-{n[0]}.md").write_text(
            GOOD_NOTE.replace("no-force-push", f"note-{n[0]}"))
        return real(cfg, r, prompt)

    monkeypatch.setattr(m, "_run_model", run_with_note)
    (root / "config.toml").write_text(f'merge_cmd = "{FAKE}"\nmax_merge_batches = 2\n')
    add_candidates(root, *[f"c{i:02d}" for i in range(45)])
    row = merge(root)
    assert row.status == "ok"
    assert call_count(fake) == 2
    assert len(processed(root)) == 40
    assert row.error == "5 candidates carried to next run"
    subjects = git(root, "log", "--format=%s").splitlines()
    assert any("[batch 1/2]" in s for s in subjects)
    assert any("[batch 2/2]" in s for s in subjects)
    assert not any("/3]" in s for s in subjects)


def test_merge_secondRun_processesRemainingFive(env):
    root, fake = env
    (root / "config.toml").write_text(f'merge_cmd = "{FAKE}"\nmax_merge_batches = 2\n')
    add_candidates(root, *[f"c{i:02d}" for i in range(45)])
    merge(root)
    before = call_count(fake)
    row = merge(root)
    assert call_count(fake) == before + 1
    assert row.sessions == 5 and row.error is None
    assert len(processed(root)) == 45


def test_merge_capZero_processesAllBatches(env):
    root, fake = env
    (root / "config.toml").write_text(f'merge_cmd = "{FAKE}"\nmax_merge_batches = 0\n')
    add_candidates(root, *[f"c{i:02d}" for i in range(45)])
    row = merge(root)
    assert call_count(fake) == 3
    assert len(processed(root)) == 45 and row.error is None
