import json

import yaml

from agent_memory.projects import MARKER, sync_projects


def _plan(pid, status, repo="/work/repoA", **kw):
    return {"id": pid, "title": f"Title {pid}", "repo": repo, "plan_file": f"/p/{pid}.md",
            "branch": f"user/{pid}", "worktree": f"/wt/{pid}", "status": status,
            "updated": "2026-11-01T00:00:00Z", **kw}


def _setup(tmp_path, plans, scope_map=None):
    reg = tmp_path / "index.json"
    reg.write_text(json.dumps({"version": 1, "plans": plans}))
    (tmp_path / "config.toml").write_text(
        "default_scope='work'\n[scope_map]\n" + "".join(f'"{k}"="{v}"\n' for k, v in (scope_map or {}).items()))
    gold = tmp_path / "gold"
    gold.mkdir()
    return reg, gold


def _front(path):
    return yaml.safe_load(path.read_text().split("---\n")[1])


def test_sync_activeStatusesBecomeNotes(pkm_root):
    reg, gold = _setup(pkm_root, [_plan("a", "in-progress"), _plan("b", "planned")])
    r = sync_projects(reg, gold)
    assert sorted(r.created) == ["a", "b"]
    assert (gold / "projects" / "a.md").exists() and (gold / "projects" / "b.md").exists()


def test_sync_inactiveStatusesArchived(pkm_root):
    reg, gold = _setup(pkm_root, [_plan("a", "in-progress")])
    sync_projects(reg, gold)
    reg.write_text(json.dumps({"plans": [_plan("a", "completed"), _plan("c", "done"), _plan("d", "archived")]}))
    r = sync_projects(reg, gold)
    assert r.archived == ["a"]
    assert (gold / "projects" / "archive" / "a.md").exists()
    assert not (gold / "projects" / "a.md").exists()
    assert not (gold / "projects" / "archive" / "c.md").exists()  # never had a note
    f = _front(gold / "projects" / "archive" / "a.md")
    assert f["status"] == "deprecated" and f["plan_status"] == "completed"


def test_sync_preservesMergedContext(pkm_root):
    reg, gold = _setup(pkm_root, [_plan("a", "in-progress")])
    sync_projects(reg, gold)
    p = gold / "projects" / "a.md"
    p.write_text(p.read_text().rstrip("\n") + "\n\nMerged prose here.\n")
    reg.write_text(json.dumps({"plans": [_plan("a", "planned", title="New")]}))
    r = sync_projects(reg, gold)
    assert r.updated == ["a"]
    assert "Merged prose here." in p.read_text()
    assert _front(p)["status"] == "stable" and _front(p)["plan_status"] == "planned"
    reg.write_text(json.dumps({"plans": [_plan("a", "done")]}))
    sync_projects(reg, gold)
    assert "Merged prose here." in (gold / "projects" / "archive" / "a.md").read_text()


def test_sync_idempotent(pkm_root):
    reg, gold = _setup(pkm_root, [_plan("a", "in-progress"), _plan("b", "completed")])
    sync_projects(reg, gold)
    before = (gold / "projects" / "a.md").read_text()
    r = sync_projects(reg, gold)
    assert (r.created, r.updated, r.archived) == ([], [], [])
    assert (gold / "projects" / "a.md").read_text() == before


def test_sync_scopeFromMap(pkm_root):
    reg, gold = _setup(pkm_root, [_plan("a", "in-progress", repo="/home/me/personal/x"), _plan("b", "in-progress")],
                       {"/home/me/personal": "personal"})
    sync_projects(reg, gold)
    assert _front(gold / "projects" / "a.md")["scope"] == "personal"
    assert _front(gold / "projects" / "b.md")["scope"] == "work"
    assert _front(gold / "projects" / "a.md")["applies_to"] == ["x"]


def test_sync_propertiesValidYaml(pkm_root):
    reg, gold = _setup(pkm_root, [_plan("a", "in-progress", title="Weird: title # with 'quotes' \"x\"", branch="b: c")])
    sync_projects(reg, gold)
    text = (gold / "projects" / "a.md").read_text()
    f = _front(gold / "projects" / "a.md")
    for k in ("type", "title", "description", "tags", "generated", "category", "scope", "status", "plan_status",
              "plan_id", "repo", "branch", "worktree", "plan_file", "applies_to"):
        assert k in f
    assert "updated" not in f and f["title"] == "Weird: title # with 'quotes' \"x\""
    assert f["category"] == "project" and f["branch"] == "b: c"
    assert MARKER in text


def test_projectNote_isOkfConformant(pkm_root):
    from agent_memory import okf
    reg, gold = _setup(pkm_root, [_plan("a", "in-progress"), _plan("b", "planned")])
    sync_projects(reg, gold)
    reg.write_text(json.dumps({"plans": [_plan("a", "in-progress"), _plan("b", "completed")]}))
    sync_projects(reg, gold)
    okf.write_index(gold)
    assert okf.check_bundle(gold) == []
    a = _front(gold / "projects" / "a.md")
    assert a["type"] == "Project" and a["status"] == "stable" and a["tags"] == ["repoA"]
    assert a["generated"] == {"by": "agent-memory/projects", "at": "2026-11-01T00:00:00Z"}
    assert a["description"] == "Plan a: Title a"
    b = _front(gold / "projects" / "archive" / "b.md")
    assert b["status"] == "deprecated" and b["type"] == "Project"


def test_sync_secondRun_changedEmptyAndBytesIdentical(pkm_root):
    reg, gold = _setup(pkm_root, [_plan("a", "in-progress", updated="2026-11-01")])
    sync_projects(reg, gold)
    before = (gold / "projects" / "a.md").read_bytes()
    assert _front(gold / "projects" / "a.md")["generated"]["at"] == "2026-11-01T00:00:00Z"
    r = sync_projects(reg, gold)
    assert (r.created, r.updated, r.archived) == ([], [], [])
    assert (gold / "projects" / "a.md").read_bytes() == before


def test_sync_noUpdated_reusesExistingGeneratedAt(pkm_root):
    plan = _plan("a", "in-progress")
    del plan["updated"]
    reg, gold = _setup(pkm_root, [plan])
    sync_projects(reg, gold)
    before = (gold / "projects" / "a.md").read_bytes()
    r = sync_projects(reg, gold)
    assert r.updated == [] and (gold / "projects" / "a.md").read_bytes() == before


def test_projectNote_showsInContextForMatchingCwd(pkm_root, tmp_path):
    from agent_memory.context import context
    reg, gold = _setup(pkm_root, [_plan("a", "in-progress")])
    sync_projects(reg, gold)
    cwd = tmp_path / "home" / "repoA"
    cwd.mkdir(parents=True)
    assert "Title a" in context(cwd, gold, home=tmp_path / "home")


def test_main_refreshesIndex(pkm_root, monkeypatch):
    _git_root(pkm_root, [_plan("a", "in-progress")], monkeypatch)
    projects_mod.main()
    assert "/projects/a.md" in (pkm_root / "gold" / "index.md").read_text()
    assert _g(pkm_root, "status", "--porcelain", "gold").strip() == ""


# --- main() commits the project note sync (so merge's clean-gold guard passes) ---
import subprocess
import sys
from pathlib import Path

from agent_memory import projects as projects_mod

_FAKE = f"{sys.executable} {Path(__file__).resolve().parent / 'fake_merge_cmd.py'}"


def _g(root, *a):
    return subprocess.run(["git", "-C", str(root), *a], capture_output=True, text=True, check=True).stdout


def _git_root(root, plans, monkeypatch):
    reg = root / "index.json"
    reg.write_text(json.dumps({"version": 1, "plans": plans}))
    (root / "config.toml").write_text(f'merge_cmd = "{_FAKE}"\n')
    (root / "curation-rubric.md").write_text("RUBRIC")
    for d in ("corrections", "preferences", "info", "projects"):
        (root / "gold" / d).mkdir(parents=True, exist_ok=True)
        (root / "gold" / d / ".gitkeep").write_text("")
    (root / "silver").mkdir(exist_ok=True)
    (root / ".gitignore").write_text("silver/\n.state/\nindex.json\nconfig.toml\ncuration-rubric.md\n")
    _g(root, "init", "-q")
    _g(root, "config", "user.email", "t@t")
    _g(root, "config", "user.name", "t")
    _g(root, "add", "-A")
    _g(root, "commit", "-qm", "init")
    monkeypatch.setenv("PKM_REGISTRY", str(reg))
    return reg


def test_main_newPlan_commitsNoteAndGoldClean(pkm_root, monkeypatch):
    _git_root(pkm_root, [_plan("a", "in-progress")], monkeypatch)
    assert projects_mod.main() == 0
    assert _g(pkm_root, "status", "--porcelain", "gold").strip() == ""
    assert _g(pkm_root, "log", "-1", "--format=%s").strip() == \
        "docs(memory): sync project notes (1 created, 0 updated, 0 archived)"


def test_main_secondRunNoChange_noCommit(pkm_root, monkeypatch):
    _git_root(pkm_root, [_plan("a", "in-progress")], monkeypatch)
    projects_mod.main()
    n = _g(pkm_root, "rev-list", "--count", "HEAD")
    projects_mod.main()
    assert _g(pkm_root, "rev-list", "--count", "HEAD") == n


def test_main_dirtyFileOutsideProjects_notCommitted(pkm_root, monkeypatch):
    _git_root(pkm_root, [_plan("a", "in-progress")], monkeypatch)
    (pkm_root / "gold" / "info" / "x.md").write_text("dirty")
    projects_mod.main()
    assert "gold/info/x.md" in _g(pkm_root, "status", "--porcelain", "-uall", "gold")
    assert "info/x.md" not in _g(pkm_root, "show", "--stat", "--format=", "HEAD")


def test_main_thenMerge_noUncommittedGuard(pkm_root, monkeypatch, tmp_path_factory):
    from agent_memory.merge import merge
    _git_root(pkm_root, [_plan("a", "in-progress")], monkeypatch)
    fake = tmp_path_factory.mktemp("fake")
    monkeypatch.setenv("FAKE_DIR", str(fake))
    with open(pkm_root / "silver" / "2026-11-15.jsonl", "w") as fh:
        fh.write(json.dumps({"id": "c1", "category": "correction", "claim": "x", "evidence": {"snippet": "s"},
                             "project": None, "scope": "work", "confidence": 0.8, "created": "2026-11-15T10:00:00Z"}) + "\n")
    projects_mod.main()
    row = merge(pkm_root)
    assert row.status == "ok" and row.sessions == 1
