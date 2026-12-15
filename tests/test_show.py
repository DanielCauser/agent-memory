import json
import os

import pytest

from agent_memory.pkm import main


def _note(gold, rel, text=None, **fm):
    p = gold / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    meta = {"category": "info", "status": "active", **fm}
    front = "\n".join(f"{k}: {v}" for k, v in meta.items())
    p.write_text(text if text is not None else f"---\n{front}\n---\n# {p.stem}\n\nBody of {p.stem}.\n")
    return p


def _show(root, path, *extra, capsys):
    rc = main(["--root", str(root), "show", path, *extra])
    cap = capsys.readouterr()
    return rc, cap.out, cap.err


def test_show_printsFileExactlyAsStored(pkm_root, capsys):
    p = _note(pkm_root / "gold", "info/a.md", "---\ncategory: info\nstatus: active\nsources: [s1]\n---\nIntro above heading.\n# A\n\nBody.\n")
    rc, out, _ = _show(pkm_root, "info/a.md", capsys=capsys)
    assert rc == 0
    assert out == p.read_text()


@pytest.mark.parametrize("path", ["../x.md", "/etc/passwd", "info/missing.md", "archive/a.md",
                                  "info/archive/a.md", "info/_dashboards/a.md", "info/index.md",
                                  "info/done.md", "info/personal.md", "top.md", ""])
def test_show_refusesDotDotAbsoluteMissingAndHidden(pkm_root, capsys, path):
    gold = pkm_root / "gold"
    _note(gold, "archive/a.md")
    _note(gold, "info/archive/a.md")
    _note(gold, "info/_dashboards/a.md")
    _note(gold, "info/index.md")
    _note(gold, "info/done.md", status="done")
    _note(gold, "info/personal.md", scope="personal")
    _note(gold, "top.md")
    rc, out, err = _show(pkm_root, path, capsys=capsys)
    assert (rc, out) == (1, "")
    assert err == f"no such note: {path}\n"


def test_show_personalNeedsFlag(pkm_root, capsys):
    _note(pkm_root / "gold", "info/p.md", scope="personal")
    assert _show(pkm_root, "info/p.md", capsys=capsys)[0] == 1
    rc, out, _ = _show(pkm_root, "info/p.md", "--personal", capsys=capsys)
    assert rc == 0 and "Body of p." in out


def test_show_refusesSymlinkOutsideGold(pkm_root, capsys, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside") / "secret.md"
    outside.write_text("---\ncategory: info\nstatus: active\n---\n# S\n\nsecret\n")
    (pkm_root / "gold" / "info").mkdir(parents=True)
    os.symlink(outside, pkm_root / "gold" / "info" / "link.md")
    rc, out, err = _show(pkm_root, "info/link.md", capsys=capsys)
    assert (rc, out) == (1, "") and "no such note" in err


def test_show_refusesSymlinkIntoArchive(pkm_root, capsys):
    gold = pkm_root / "gold"
    _note(gold, "archive/old.md")
    (gold / "info").mkdir(parents=True)
    os.symlink(gold / "archive" / "old.md", gold / "info" / "link.md")
    rc, out, err = _show(pkm_root, "info/link.md", capsys=capsys)
    assert (rc, out) == (1, "") and "no such note" in err


def test_show_logsCmdAndPath(pkm_root, capsys):
    _note(pkm_root / "gold", "info/a.md")
    (pkm_root / "config.toml").write_text("")
    assert _show(pkm_root, "info/a.md", capsys=capsys)[0] == 0
    rec = json.loads((pkm_root / ".state" / "usage.jsonl").read_text().splitlines()[0])
    assert rec["cmd"] == "show" and rec["path"] == "info/a.md"


def test_show_failure_logsNothing(pkm_root, capsys):
    (pkm_root / "config.toml").write_text("")
    assert _show(pkm_root, "info/none.md", capsys=capsys)[0] == 1
    assert not (pkm_root / ".state" / "usage.jsonl").exists()


def test_show_noConfig_writesNoLog(pkm_root, capsys):
    _note(pkm_root / "gold", "info/a.md")
    assert _show(pkm_root, "info/a.md", capsys=capsys)[0] == 0
    assert not (pkm_root / ".state").exists()


def test_show_refusesNonMarkdownFiles(pkm_root, capsys):
    gold = pkm_root / "gold"
    for rel in ("info/.env", "info/secrets.txt", ".obsidian/workspace.json"):
        (gold / rel).parent.mkdir(parents=True, exist_ok=True)
        (gold / rel).write_text("SECRET=1\n")
    os.symlink(gold / "info" / "secrets.txt", gold / "info" / "x.md")
    for rel in ("info/.env", "info/secrets.txt", ".obsidian/workspace.json", "info/x.md"):
        rc, out, err = _show(pkm_root, rel, capsys=capsys)
        assert (rc, out, err) == (1, "", f"no such note: {rel}\n"), rel
