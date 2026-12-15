import dataclasses
import json
import os
import subprocess
import sys
import re
import shlex

import pytest

from agent_memory import presets
from agent_memory.presets import PRESETS, Preset, allowlist_snippet, preset_names

FORBIDDEN = list(presets.FORBIDDEN_FLAGS)


def _all_text():
    for name, p in PRESETS.items():
        yield p.extract_cmd
        yield p.merge_cmd
        yield p.hook_doc
        yield allowlist_snippet(name)


def test_presets_allHarnessesPresent():
    assert set(PRESETS) == {"claude", "codex", "opencode", "pi"}
    assert preset_names() == ["claude", "codex", "opencode", "pi"]
    assert all(isinstance(p, Preset) for p in PRESETS.values())


def test_presets_mergeAllowsEditsOnly():
    assert "acceptEdits" in PRESETS["claude"].merge_cmd
    assert "workspace-write" in PRESETS["codex"].merge_cmd
    for text in _all_text():
        for bad in FORBIDDEN:
            assert bad.lower() not in text.lower()


def test_presets_frozen():
    with pytest.raises(dataclasses.FrozenInstanceError):
        PRESETS["claude"].binary = "x"


@pytest.mark.parametrize("name", ["claude", "codex", "opencode", "pi"])
def test_presets_cmdsParseAndStartWithBinary(name):
    p = PRESETS[name]
    assert p.binary
    for cmd in (p.extract_cmd, p.merge_cmd):
        assert shlex.split(cmd)[0] == p.binary
    assert p.hook_doc.strip()


def test_presets_claudeExtractNoToolsNoSession():
    argv = shlex.split(PRESETS["claude"].extract_cmd)
    assert "--no-session-persistence" in argv
    assert argv[argv.index("--tools") + 1] == ""
    assert "--model" in argv and "haiku" in argv


def test_presets_claudeHookDocHasJson():
    doc = PRESETS["claude"].hook_doc
    m = re.search(r"\{.*\}", doc, re.S)
    data = json.loads(m.group(0))
    assert "SessionStart" in data["hooks"]
    assert "pkm context" in data["hooks"]["SessionStart"][0]["hooks"][0]["command"]
    assert "~/.claude/CLAUDE.md" in doc


def test_presets_hookDocInstructionFiles():
    assert "~/.codex/AGENTS.md" in PRESETS["codex"].hook_doc
    assert "~/.config/opencode/AGENTS.md" in PRESETS["opencode"].hook_doc
    assert "~/.pi/agent/AGENTS.md" in PRESETS["pi"].hook_doc


def test_allowlistSnippet_claude():
    s = allowlist_snippet("claude")
    assert "Bash(pkm recall:*)" in s and "Bash(pkm context:*)" in s
    assert "permissions" in json.loads(s)


def test_allowlistSnippet_others_nonempty_and_unknown_raises():
    for n in ("codex", "opencode", "pi"):
        assert "pkm" in allowlist_snippet(n)
    with pytest.raises(KeyError):
        allowlist_snippet("nope")


def test_import_has_no_side_effects(tmp_path):
    env = {**os.environ, "HOME": str(tmp_path)}
    r = subprocess.run([sys.executable, "-c", "import agent_memory.presets"], env=env,
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert list(tmp_path.iterdir()) == []


def test_hookDocs_noClaimThatHarnessHasNoHook():
    for p in PRESETS.values():
        assert " has no session-start hook" not in p.hook_doc.lower()
        assert "has no session" not in p.hook_doc.lower()


def test_allowlistSnippets_allowPkmShow():
    assert "Bash(pkm show:*)" in allowlist_snippet("claude")
    assert 'prefix_rule(pattern=["pkm", "show"], decision="allow")' in allowlist_snippet("codex")
    assert "pkm show" in allowlist_snippet("opencode")
    assert "pkm show" in allowlist_snippet("pi")


def test_hookDocs_tellAgentToReadWithPkmShow():
    for name, p in PRESETS.items():
        assert "pkm show" in p.hook_doc, name
