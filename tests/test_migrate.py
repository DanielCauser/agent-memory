import subprocess

import pytest

from agent_memory.migrate import MigrateError, migrate_vault, verify_note
from agent_memory.okf import check_bundle, parse_front
from agent_memory.pkm import main

COR = """---
slug: use-uv
category: correction
scope: work
status: active
updated: 2026-03-04
sources: [c1, c2]
applies_to: [python]
triggers: [pip]
---
# Use uv

Use uv, not pip. See [[old-pip]] and [[ghost-note]].
"""
OLD = """---
slug: old-pip
category: correction
scope: work
status: superseded
superseded_by: "[[use-uv]]"
updated: 2026-01-02
sources: [c0]
applies_to: [python]
triggers: [pip]
---
# Old pip rule

Use pip.
"""
PREF = """---
slug: terse
category: preference
scope: personal
status: active
updated: not-a-date
sources: [c3]
applies_to: [all]
triggers: [reply]
---
# Terse replies

Keep replies short.
"""
PROJ = """---
plan_id: p1
repo: r
branch: b
worktree: w
plan_file: f.md
status: in-progress
updated: 2026-02-01
applies_to: [r]
---
# Ship it

Body text. See [[use-uv]].

<!-- merged-context -->
Extra  spaces here.
"""
ARCH = PROJ.replace("p1", "p0").replace("in-progress", "done").replace("# Ship it", "# Old plan")


def git(root, *a):
    return subprocess.run(["git", "-C", str(root), *a], capture_output=True, text=True, check=True).stdout


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path_factory):
    home = tmp_path_factory.mktemp("home")
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(home / "gitconfig"))
    monkeypatch.delenv("PKM_ROOT", raising=False)


@pytest.fixture
def vault(tmp_path):
    root = tmp_path / "v"
    gold = root / "gold"
    for f in ("corrections", "preferences", "info", "projects/archive"):
        (gold / f).mkdir(parents=True)
    (root / "config.toml").write_text("")
    for rel, text in {"corrections/use-uv.md": COR, "corrections/old-pip.md": OLD,
                      "preferences/terse.md": PREF, "projects/p1.md": PROJ,
                      "projects/archive/p0.md": ARCH}.items():
        (gold / rel).write_text(text)
    git(root, "init", "-q")
    git(root, "config", "user.name", "Test User")
    git(root, "config", "user.email", "t@localhost")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "legacy")
    return root


def fm(root, rel):
    return parse_front((root / "gold" / rel).read_text())


def test_migrate_legacyVaultBecomesConformant(vault):
    rep = migrate_vault(vault)
    assert len(rep.converted) == 5
    assert check_bundle(vault / "gold") == []
    assert git(vault, "log", "-1", "--format=%s").strip() == "docs(memory): migrate vault to OKF v0.3"
    assert git(vault, "status", "--porcelain").strip() == ""
    old = fm(vault, "corrections/old-pip.md")
    assert old["status"] == "deprecated" and old["superseded_by"] == "/corrections/use-uv.md"
    assert old["type"] == "Correction" and old["tags"] == ["python"] and old["category"] == "correction"
    assert "updated" not in old and old["sources"] == [{"id": "c0", "resource": "silver/unknown"}]
    assert old["title"] == "Old pip rule" and old["description"] == "Use pip."
    body = (vault / "gold/corrections/use-uv.md").read_text()
    assert "[Old pip rule](/corrections/old-pip.md)" in body and "[[" not in body
    assert "and ghost-note." in body  # unknown slug becomes plain text


def test_migrate_unresolvableSupersededByIsReported(vault):
    p = vault / "gold/corrections/old-pip.md"
    p.write_text(OLD.replace("[[use-uv]]", "[[nope]]"))
    git(vault, "commit", "-qam", "edit")
    rep = migrate_vault(vault)
    assert any("old-pip.md" in x and "superseded_by" in x for x in rep.problems)
    f = fm(vault, "corrections/old-pip.md")
    assert "superseded_by" not in f and f["status"] == "deprecated"


def test_migrate_generatedAtAndBody(vault):
    migrate_vault(vault)
    assert fm(vault, "corrections/use-uv.md")["generated"] == {"by": "agent-memory/migrate", "at": "2026-03-04T00:00:00Z"}
    pref = fm(vault, "preferences/terse.md")["generated"]
    assert pref["at"].endswith("Z") and pref["at"] != "not-a-dateT00:00:00Z"
    new = (vault / "gold/projects/p1.md").read_text()
    assert new.endswith("<!-- merged-context -->\nExtra  spaces here.\n")
    assert "Body text. See [Use uv](/corrections/use-uv.md)." in new


def test_migrate_projectNotes(vault):
    migrate_vault(vault)
    p = fm(vault, "projects/p1.md")
    assert (p["type"], p["status"], p["plan_status"]) == ("Project", "stable", "in-progress")
    assert p["title"] == "Ship it" and p["description"] == "Plan p1: Ship it" and p["tags"] == ["r"]
    assert p["generated"]["at"] == "2026-02-01T00:00:00Z" and p["plan_id"] == "p1"
    a = fm(vault, "projects/archive/p0.md")
    assert (a["type"], a["status"], a["plan_status"]) == ("Project", "deprecated", "done")


def test_migrate_reportsLeftoverCode(vault, capsys):
    (vault / "tools").mkdir()
    (vault / "pyproject.toml").write_text("")
    rep = migrate_vault(vault)
    assert rep.leftover_code == ["tools/", "pyproject.toml"]
    assert main(["--root", str(vault), "migrate"]) == 0  # second run: nothing to convert
    git(vault, "reset", "-q", "--hard", "HEAD~1")
    assert main(["--root", str(vault), "migrate"]) == 0
    out = capsys.readouterr().out
    assert "Remove them yourself so the guard passes" in out and "Nothing is deleted automatically" in out
    assert (vault / "tools").is_dir()


def test_migrate_dryRunWritesNothing(vault):
    head = git(vault, "rev-parse", "HEAD")
    rep = migrate_vault(vault, dry_run=True)
    assert len(rep.converted) == 5
    assert git(vault, "status", "--porcelain").strip() == ""
    assert git(vault, "rev-parse", "HEAD") == head


def test_migrate_idempotent(vault):
    migrate_vault(vault)
    head = git(vault, "rev-parse", "HEAD")
    assert migrate_vault(vault).converted == []
    assert git(vault, "rev-parse", "HEAD") == head


def test_migrate_dirtyGoldRefused(vault):
    (vault / "gold/info/x.md").write_text("hi")
    with pytest.raises(MigrateError, match="uncommitted"):
        migrate_vault(vault)
    assert (vault / "gold/corrections/use-uv.md").read_text() == COR


def test_migrate_invalidBundleRollsBack(vault):
    (vault / "gold/log.md").write_text("---\nx: 1\n---\n")
    git(vault, "add", "-A")
    git(vault, "commit", "-qm", "bad log")
    with pytest.raises(MigrateError, match="log.md"):
        migrate_vault(vault)
    assert (vault / "gold/corrections/use-uv.md").read_text() == COR
    assert git(vault, "status", "--porcelain").strip() == ""


def test_migrate_notAVault(tmp_path):
    with pytest.raises(MigrateError):
        migrate_vault(tmp_path)


def test_verify_addsHumanEntry(vault):
    migrate_vault(vault)
    gen = fm(vault, "corrections/use-uv.md")["generated"]
    verify_note(vault, "use-uv")
    f = fm(vault, "corrections/use-uv.md")
    assert f["verified"][0]["by"] == "human:test-user" and f["verified"][0]["at"].endswith("Z")
    assert f["generated"] == gen
    assert git(vault, "log", "-1", "--format=%s").strip() == "docs(memory): verify use-uv"
    verify_note(vault, "use-uv", who="bob")
    assert [v["by"] for v in fm(vault, "corrections/use-uv.md")["verified"]] == ["human:test-user", "human:bob"]
    assert check_bundle(vault / "gold") == []


def test_verify_bareMappingBecomesList(vault):
    migrate_vault(vault)
    p = vault / "gold/corrections/use-uv.md"
    p.write_text(p.read_text().replace("generated:", "verified: {by: human:a, at: '2026-04-01T00:00:00Z'}\ngenerated:", 1))
    git(vault, "commit", "-qam", "x")
    verify_note(vault, "use-uv", who="b")
    assert len(fm(vault, "corrections/use-uv.md")["verified"]) == 2


def test_verify_unknownSlug_errors(vault, capsys):
    with pytest.raises(MigrateError, match="No note"):
        verify_note(vault, "nope", who="a")
    assert main(["--root", str(vault), "verify", "nope"]) == 1
    assert "No note" in capsys.readouterr().err


def test_verify_ambiguousSlug_errors(vault):
    (vault / "gold/info/use-uv.md").write_text(COR)
    with pytest.raises(MigrateError, match="more than one"):
        verify_note(vault, "use-uv", who="a")


def test_verify_noNameErrors(vault):
    git(vault, "config", "user.name", "")
    with pytest.raises(MigrateError, match="--as"):
        verify_note(vault, "use-uv")


def test_cli_verifyAs(vault, capsys):
    assert main(["--root", str(vault), "verify", "use-uv", "--as", "zed"]) == 0
    assert fm(vault, "corrections/use-uv.md")["verified"][0]["by"] == "human:zed"
