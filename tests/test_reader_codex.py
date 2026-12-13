import os
import shutil
import time
from pathlib import Path

from agent_memory.cursor import Cursor
from agent_memory.readers import codex

FIX = Path(__file__).parent / "fixtures" / "codex"
FUTURE = time.time() + 10 * 3600


def test_read_mapsRoles(tmp_path):
    rows = list(codex.read_new(FIX, Cursor(tmp_path), FUTURE, 2))
    assert [r.role for r in rows] == ["user", "tool_use", "tool_result", "assistant"]
    assert [r.seq for r in rows] == [0, 1, 2, 3]
    assert rows[0].text == "show demo.txt"
    assert rows[1].tool_name == "shell" and "cat" in rows[1].tool_input
    assert rows[2].tool_name == "shell" and rows[2].tool_output == "hello demo"
    assert rows[3].text == "It says hello demo."
    assert rows[0].session_id == "codex-1" and rows[0].project_dir == "/Users/demo/proj"
    assert rows[0].started_at == "2026-10-03T08:00:00.000Z" and rows[0].harness == "codex"


def test_read_quietHours(tmp_path):
    src = tmp_path / "src"
    shutil.copytree(FIX, src)
    now = time.time()
    for f in src.rglob("*.jsonl"):
        os.utime(f, (now - 600, now - 600))
    assert list(codex.read_new(src, Cursor(tmp_path), now, 2)) == []
    assert list(codex.read_new(src, Cursor(tmp_path), now + 7200, 2))


def test_read_secondRunYieldsNothing(tmp_path):
    c = Cursor(tmp_path)
    assert list(codex.read_new(FIX, c, FUTURE, 2))
    assert list(codex.read_new(FIX, c, FUTURE, 2)) == []


def test_read_appended(tmp_path):
    src = tmp_path / "src"
    shutil.copytree(FIX, src)
    c = Cursor(tmp_path)
    list(codex.read_new(src, c, FUTURE, 2))
    f = next(src.rglob("*.jsonl"))
    with open(f, "a") as fh:
        fh.write('{"timestamp":"2026-10-03T09:00:00.000Z","type":"response_item","payload":{"type":"message","role":"user","content":[{"type":"input_text","text":"thanks"}]}}\n')
    rows = list(codex.read_new(src, c, FUTURE, 2))
    assert [r.text for r in rows] == ["thanks"]
    assert rows[0].session_id == "codex-1" and rows[0].seq == 4 and rows[0].project_dir == "/Users/demo/proj"


def test_read_halfWrittenTailRetried(tmp_path):
    src = tmp_path / "src"
    shutil.copytree(FIX, src)
    f = next(src.rglob("*.jsonl"))
    full = '{"timestamp":"2026-10-03T09:00:00.000Z","type":"response_item","payload":{"type":"message","role":"user","content":[{"type":"input_text","text":"later"}]}}'
    c = Cursor(tmp_path)
    with open(f, "a") as fh:
        fh.write(full[:60])
    assert len(list(codex.read_new(src, c, FUTURE, 2))) == 4
    with open(f, "a") as fh:
        fh.write(full[60:] + "\n")
    assert [r.text for r in codex.read_new(src, c, FUTURE, 2)] == ["later"]


def test_read_environmentContextNotFirstUserMessage(tmp_path):
    rows = list(codex.read_new(FIX, Cursor(tmp_path), FUTURE, 2))
    assert rows[0].role == "user" and not rows[0].text.startswith("<environment_context>")
    assert all("environment_context" not in r.text for r in rows)


def test_read_metaOnlyFileYieldsNothing(tmp_path):
    d = tmp_path / "src" / "2026" / "10" / "04"
    d.mkdir(parents=True)
    (d / "rollout-2026-10-04T08-00-00-aaaa.jsonl").write_text(
        '{"timestamp":"2026-10-04T08:00:00.000Z","type":"session_meta","payload":{"id":"x","cwd":"/Users/demo/proj"}}\n')
    assert list(codex.read_new(tmp_path / "src", Cursor(tmp_path), FUTURE, 2)) == []


def test_read_legacyFlatFormAndFilenameSessionId(tmp_path):
    d = tmp_path / "src" / "2026" / "10" / "04"
    d.mkdir(parents=True)
    (d / "rollout-2026-10-04T08-00-00-demo-sid.jsonl").write_text(
        '{"type":"message","role":"user","content":[{"type":"input_text","text":"hi"}]}\n'
        '{"type":"message","role":"assistant","content":[{"type":"output_text","text":"yo"}]}\n')
    rows = list(codex.read_new(tmp_path / "src", Cursor(tmp_path), FUTURE, 2))
    assert [(r.role, r.text) for r in rows] == [("user", "hi"), ("assistant", "yo")]
    assert rows[0].session_id == "sid"


def test_read_nonDictJsonLines_skipped(tmp_path):
    src = tmp_path / "src"
    shutil.copytree(FIX, src)
    f = next(src.rglob("*.jsonl"))
    with open(f, "a") as fh:
        fh.write('[1, 2]\n"text"\n42\nnull\n')
        fh.write('{"timestamp":"2026-10-03T09:00:00.000Z","type":"response_item","payload":{"type":"message","role":"user","content":[{"type":"input_text","text":"thanks"}]}}\n')
    rows = list(codex.read_new(src, Cursor(tmp_path), FUTURE, 2))
    assert rows[-1].text == "thanks" and len(rows) == 5
