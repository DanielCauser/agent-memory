import json
import subprocess
import sys
from pathlib import Path

from tests.test_recall import note
from agent_memory.context import context


def test_context_matchingRepo_returnsNote(tmp_path):
    gold = tmp_path / "gold"
    note(gold, "info/a.md", "Repo note", "About it.", category="info", applies_to="[my-repo, other]")
    note(gold, "projects/p.md", "Proj", "Active.", category="project", status="in-progress",
         applies_to="[my-repo]")
    out = context(Path("/x/my-repo"), gold)
    assert "Repo note - About it." in out and "Proj" in out
    assert "Repo note" in context(Path("/h/me/other/deep/sub"), gold, home=Path("/h/me"))


def test_context_unmatchedFolder_empty(tmp_path):
    gold = tmp_path / "gold"
    note(gold, "info/a.md", "A", category="info", applies_to="[my-repo]")
    assert context(Path("/tmp"), gold) == ""


def test_context_noAppliesTo_neverPushed(tmp_path):
    gold = tmp_path / "gold"
    note(gold, "info/a.md", "A", "my-repo is here.", category="info", triggers="[my-repo]")
    assert context(Path("/x/my-repo"), gold) == ""


def test_context_cappedAt1000(tmp_path):
    gold = tmp_path / "gold"
    for i in range(10):
        note(gold, f"info/n{i}.md", f"N{i}", "S. " + "y" * 300, category="info", applies_to="[my-repo]")
    assert len(context(Path("/x/my-repo"), gold)) <= 1000


def test_context_hookJsonShape(pkm_root):
    note(pkm_root / "gold", "info/a.md", "A", "Hi.", category="info", applies_to="[my-repo]")
    r = subprocess.run([sys.executable, "-m", "agent_memory.pkm", "context", "--cwd", "/x/my-repo", "--hook"],
                       capture_output=True, text=True, cwd=Path(__file__).parent.parent)
    d = json.loads(r.stdout)
    assert d["hookSpecificOutput"]["hookEventName"] == "SessionStart"
    assert "A - Hi." in d["hookSpecificOutput"]["additionalContext"]
    r = subprocess.run([sys.executable, "-m", "agent_memory.pkm", "context", "--cwd", "/tmp", "--hook"],
                       capture_output=True, text=True, cwd=Path(__file__).parent.parent)
    assert r.stdout == ""


def test_context_batchEnv_silent(pkm_root):
    import os
    note(pkm_root / "gold", "info/a.md", "A", "Hi.", category="info", applies_to="[my-repo]")
    r = subprocess.run([sys.executable, "-m", "agent_memory.pkm", "context", "--cwd", "/x/my-repo"],
                       capture_output=True, text=True, cwd=Path(__file__).parent.parent,
                       env={**os.environ, "PKM_BATCH": "1"})
    assert r.stdout == ""


def _git_init(path: Path):
    path.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(path)], check=True)


def test_context_genericParentsDoNotMatch(tmp_path):
    gold = tmp_path / "gold"
    home = tmp_path / "Users" / "x"
    cwd = home / "skills" / "foo-style"
    cwd.mkdir(parents=True)
    for name in ("users", "x", "projects", "documents", "acme-worktrees"):
        note(gold, f"info/{name}.md", name, category="info", applies_to=f"[{name}]")
    note(gold, "info/skills.md", "Skills note", category="info", applies_to="[skills]")
    out = context(cwd, gold, home=home)
    assert "Skills note" in out
    for name in ("users", "projects", "documents", "acme-worktrees"):
        assert f"info/{name}.md" not in out
    assert "info/x.md" not in out  # home dir itself
    out2 = context(home / "Projects" / "acme-worktrees" / "feat", gold, home=home)
    assert out2 == ""


def test_context_gitToplevelBasenameMatches(tmp_path):
    gold = tmp_path / "gold"
    repo = tmp_path / "elsewhere" / "Acme"
    _git_init(repo)
    sub = repo / "src" / "deep"
    sub.mkdir(parents=True)
    note(gold, "info/a.md", "Acme note", category="info", applies_to="[acme]")
    assert "Acme note" in context(sub, gold, home=tmp_path / "nohome")


def test_context_onlyActiveProjects(tmp_path):
    gold = tmp_path / "gold"
    for st in ("done", "completed", "archived", "superseded"):
        note(gold, f"projects/{st}.md", f"P {st}", category="project", status=st, applies_to="[my-repo]")
    note(gold, "projects/ok.md", "P planned", category="project", status="planned", applies_to="[my-repo]")
    out = context(Path("/x/my-repo"), gold)
    assert "P planned" in out and out.count("(projects/") == 1


def test_context_tiesNewestFirst(tmp_path):
    gold = tmp_path / "gold"
    note(gold, "info/a.md", "Aaa old", category="info", applies_to="[my-repo]", updated="2026-08-01")
    note(gold, "info/b.md", "Bbb new", category="info", applies_to="[my-repo]", updated="'2026-11-08T12:59:19Z'")
    out = context(Path("/x/my-repo"), gold)
    assert out.index("Bbb") < out.index("Aaa")


def _git(*a, cwd):
    subprocess.run(["git", *a], cwd=cwd, check=True, capture_output=True,
                   env={**__import__("os").environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
                        "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"})


def test_context_worktreeMatchesMainRepoName(tmp_path):
    gold = tmp_path / "gold"
    home = tmp_path / "home"
    repo = home / "Projects" / "acme"
    _git("init", "-q", str(repo), cwd=tmp_path)
    _git("commit", "-q", "--allow-empty", "-m", "i", cwd=repo)
    wt = home / "Projects" / "acme-worktrees" / "feat-x"
    wt.parent.mkdir(parents=True)
    _git("worktree", "add", "-q", "-b", "feat-x", str(wt), cwd=repo)
    note(gold, "info/a.md", "Acme note", category="info", applies_to="[acme]")
    assert "Acme note" in context(wt, gold, home=home)


def test_context_homeAndGenericCwdMatchNothing(tmp_path):
    gold = tmp_path / "gold"
    home = tmp_path / "home"
    docs = home / "Projects" / "Documents"
    docs.mkdir(parents=True)
    note(gold, "info/h.md", "Home", category="info", applies_to="[home]")
    note(gold, "info/s.md", "Docs", category="info", applies_to="[documents]")
    assert context(home, gold, home=home) == ""
    assert context(docs, gold, home=home) == ""


def test_context_okfProjectNotes_stableActive_deprecatedHidden(tmp_path):
    gold = tmp_path / "gold"
    note(gold, "projects/p.md", "Live", "Active.", type="Project", status="stable", tags="[my-repo]")
    note(gold, "projects/q.md", "Gone", "Old.", type="Project", status="deprecated", tags="[my-repo]")
    out = context(Path("/x/my-repo"), gold)
    assert "Live" in out and "Gone" not in out


def test_context_logRecordNamesCmd(tmp_path):
    gold = tmp_path / "gold"
    note(gold, "info/a.md", "A", category="info", applies_to="[demo]")
    (tmp_path / "config.toml").write_text("")
    proj = tmp_path / "home" / "demo"
    proj.mkdir(parents=True)
    context(proj, gold, home=tmp_path / "home")
    rec = json.loads((tmp_path / ".state" / "usage.jsonl").read_text().splitlines()[0])
    assert rec["cmd"] == "context"
