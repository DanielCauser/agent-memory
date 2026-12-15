"""Harness presets: ready-made extract and merge commands for `pkm init`.

How the two stages call the command:
  extract: the prompt follows `--` as the last argument. The reply is read from stdout.
  merge:   the prompt arrives on stdin. The cwd is gold/. The model may edit files there only.

Checked on 2026-12-13: claude and pi flags, verified locally with `--help`.
NOT verified on a live CLI: codex and opencode flags (taken from their docs). Source per flag is named next to each preset.
No preset uses an unsandboxed or permission-bypass mode.
"""
from __future__ import annotations

import json
from dataclasses import dataclass


# Flags and modes that bypass permissions. No preset and no merge command may use them.
FORBIDDEN_FLAGS = ("--dangerously-skip-permissions", "bypassPermissions", "danger-full-access", "--yolo", "--full-auto")


@dataclass(frozen=True)
class Preset:
    extract_cmd: str
    merge_cmd: str
    binary: str
    hook_doc: str


_CLAUDE_HOOK = {"hooks": {"SessionStart": [{"hooks": [{"type": "command", "command": 'pkm context --cwd "$PWD" --hook'}]}]}}

_CLAUDE_ALLOW = {"permissions": {"allow": ["Bash(pkm recall:*)", "Bash(pkm show:*)", "Bash(pkm context:*)"]}}

# claude. Source: `claude --help` (Claude Code, run locally 2026-12-13).
#   -p/--print                  headless, reply on stdout
#   --model haiku|sonnet        aliases accepted by --model
#   --no-session-persistence    no session file on disk (print mode only)
#   --tools ""                  empty string = no built-in tools
#   --permission-mode acceptEdits, --allowedTools Read Write Edit Glob Grep   (merge: edits, no Bash)
_CLAUDE = Preset(
    extract_cmd='claude -p --model haiku --no-session-persistence --tools ""',
    merge_cmd="claude -p --model sonnet --permission-mode acceptEdits --allowedTools Read Write Edit Glob Grep",
    binary="claude",
    hook_doc=(
        "Wire read-back for Claude Code in two steps. pkm never edits these files.\n"
        "1. Add this SessionStart hook to ~/.claude/settings.json (merge it with your existing hooks):\n"
        + json.dumps(_CLAUDE_HOOK, indent=2)
        + "\n2. Add one line to ~/.claude/CLAUDE.md: "
        "\"Before you start work, run `pkm recall \\\"<topic>\\\"` for past decisions. Read a match with `pkm show <path>` before you act on it.\"\n"
    ),
)

# codex. Source: https://developers.openai.com/codex/noninteractive and
# https://developers.openai.com/codex/cli/reference (fetched 2026-12-13).
# NOT VERIFIED on a live CLI: codex is not installed on the build machine.
#   exec                         non-interactive subcommand, final message on stdout, progress on stderr
#   --sandbox read-only | workspace-write   (workspace-write = writes inside cwd only)
#   --skip-git-repo-check, --ephemeral      documented for exec
#   -m/--model                   documented. The model name gpt-5.1-codex-mini is NOT VERIFIED: change it if your plan lacks it.
#   trailing `-`                 documented: read the prompt from stdin (merge). Extract passes the prompt after `--`.
_CODEX = Preset(
    extract_cmd="codex exec --sandbox read-only --skip-git-repo-check --ephemeral -m gpt-5.1-codex-mini",
    merge_cmd="codex exec --sandbox workspace-write --skip-git-repo-check --ephemeral -",
    binary="codex",
    hook_doc=(
        "pkm does not wire a session-start hook for Codex. Use the instruction file instead.\n"
        "Add this line to ~/.codex/AGENTS.md. pkm never edits this file.\n"
        "\"Before you start work, run `pkm context --cwd \\\"$PWD\\\"` and `pkm recall \\\"<topic>\\\"` for past decisions. Read a match with `pkm show <path>` before you act on it.\"\n"
    ),
)

# opencode. Source: https://opencode.ai/docs/cli/ (`opencode run` runs a prompt without the TUI).
# NOT VERIFIED on a live CLI: the installed opencode binary was killed (rc=137) on `--help` in the build sandbox.
# No extract model flag: opencode uses your configured model. Add `-m provider/model` to pin one.
# No per-run flag limits edits to cwd. Control it with the `permission` setting in opencode.json (see hook_doc).
_OPENCODE = Preset(
    extract_cmd="opencode run",
    merge_cmd="opencode run",
    binary="opencode",
    hook_doc=(
        "pkm does not wire a session-start hook for opencode. Use the instruction file instead.\n"
        "Add this line to ~/.config/opencode/AGENTS.md. pkm never edits this file.\n"
        "\"Before you start work, run `pkm context --cwd \\\"$PWD\\\"` and `pkm recall \\\"<topic>\\\"` for past decisions. Read a match with `pkm show <path>` before you act on it.\"\n"
        "For merge, opencode has no flag that limits edits to the working folder.\n"
        "Set `permission` in opencode.json so edits are allowed and shell commands are denied. See https://opencode.ai/docs/permissions/.\n"
    ),
)

# pi. Source: `pi --help` (run locally 2026-12-13).
#   -p, --no-session, --no-extensions, --no-mcp, --no-context-files, --no-skills, --no-approve, --thinking off, --no-tools
#   --tools <list>   built-in tool names: read, bash, edit, write, grep, find, ls
# No model flag: pi uses your configured model. Add `--model <pattern>` to pin one.
# Merge keeps edit and write but drops bash. pi has no cwd sandbox, so the merge step's own guard checks the result.
# NOT VERIFIED: that `pi -p` reads the merge prompt from stdin. Test it with `pkm merge` on a scratch vault.
_PI = Preset(
    extract_cmd="pi -p --no-session --no-extensions --no-mcp --no-context-files --no-skills --no-approve --thinking off --no-tools",
    merge_cmd="pi -p --no-session --no-extensions --no-mcp --no-context-files --no-skills --no-approve --tools read,edit,write,grep,find,ls",
    binary="pi",
    hook_doc=(
        "pkm does not wire a session-start hook for pi. Use the instruction file instead.\n"
        "Add this line to ~/.pi/agent/AGENTS.md. pkm never edits this file.\n"
        "\"Before you start work, run `pkm context --cwd \\\"$PWD\\\"` and `pkm recall \\\"<topic>\\\"` for past decisions. Read a match with `pkm show <path>` before you act on it.\"\n"
        "pi has no per-command allowlist. Keep the bash tool on, and approve `pkm` calls when pi asks.\n"
    ),
)

PRESETS: dict[str, Preset] = {"claude": _CLAUDE, "codex": _CODEX, "opencode": _OPENCODE, "pi": _PI}

_ALLOWLIST_OTHER = {
    # Codex rules: https://developers.openai.com/codex/ (Rules / execpolicy). NOT VERIFIED on a live CLI.
    "codex": (
        "Codex has no JSON allowlist. Use a rules file, for example ~/.codex/rules/pkm.rules:\n"
        'prefix_rule(pattern=["pkm", "recall"], decision="allow")\n'
        'prefix_rule(pattern=["pkm", "show"], decision="allow")\n'
        'prefix_rule(pattern=["pkm", "context"], decision="allow")\n'
        "If your Codex version lacks rules files, approve `pkm recall`, `pkm show` and `pkm context` when Codex asks.\n"
    ),
    # opencode permissions: https://opencode.ai/docs/permissions/. NOT VERIFIED on a live CLI.
    "opencode": (
        "Set the `permission` key in opencode.json so `pkm recall *`, `pkm show *` and `pkm context *` are allowed.\n"
        "See https://opencode.ai/docs/permissions/ for the exact syntax of your version.\n"
        "If unsure, approve `pkm recall`, `pkm show` and `pkm context` when opencode asks.\n"
    ),
    "pi": (
        "pi has no per-command allowlist. Approve `pkm recall`, `pkm show` and `pkm context` when pi asks.\n"
    ),
}


def preset_names() -> list[str]:
    return sorted(PRESETS)


def allowlist_snippet(harness: str) -> str:
    """Text that lets a harness run `pkm recall`, `pkm show` and `pkm context` without a prompt. Raises KeyError if unknown."""
    if harness not in PRESETS:
        raise KeyError(harness)
    if harness == "claude":
        return json.dumps(_CLAUDE_ALLOW, indent=2) + "\n"
    return _ALLOWLIST_OTHER[harness]
