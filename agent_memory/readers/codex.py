"""Codex CLI reader over ~/.codex/sessions/YYYY/MM/DD/rollout-<ts>-<uuid>.jsonl (read-only).

Derived from the public openai/codex source (main @ 31cc1e26364623a7c47959bfba8cd4a03337f9f5):
  codex-rs/rollout/src/recorder.rs   file naming, `RolloutLineRef` = {timestamp, ordinal?, <flattened RolloutItem>}
  codex-rs/protocol/src/protocol.rs  `SessionMeta` (id, timestamp, cwd, ...)
  codex-rs/protocol/src/models.rs    `ResponseItem`, `ContentItem`, `FunctionCallOutputBody`
No real session was inspected on the build machine; the shape below comes from that source only.

On-disk shape, one JSON object per line, wrapped form {timestamp, type, payload}:

  type "session_meta"   payload {id, timestamp, cwd, ...}                    first line
  type "response_item"  payload.type is one of
    "message"                  role user|assistant|developer|system; content: [ {type:"input_text"|"output_text", text} ]
    "function_call"            name, arguments (a JSON *string*), call_id
    "local_shell_call"         call_id, action:{type:"exec", command:[...]}      -> tool "local_shell"
    "custom_tool_call"         name, input (string), call_id
    "function_call_output" | "custom_tool_call_output"   call_id, output: string | [ {type:"input_text",text} ]
    "reasoning" and anything else                                              -> skipped
  type "event_msg" | "turn_context" | "compacted" | unknown                     noise, skipped
Legacy flat form (early CLI builds; NOT verified against source): the response item is the line itself
({type:"message", role, content}), and the meta line has `id` and `timestamp` but no `type`. Both are accepted.

Mapping: user -> "user"; assistant text -> "assistant"; function/shell/custom call -> "tool_use";
call output -> "tool_result" (tool_name resolved from call_id within the same read). Reasoning and
developer/system rows are dropped.
Injected context: Codex writes harness-generated user-role messages at session start. A user message whose
text starts with `<environment_context>`, `<user_instructions>` or `# AGENTS.md instructions` is dropped, so
it never counts as the first user message (PKM_BATCH detection, min_user_messages).
Cursor state per file: {offset, size, seq, started_at, session_id, cwd}. `session_id` comes from the meta line,
else the uuid at the end of the filename; `cwd` comes from the meta line.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Iterator

from agent_memory.bronze import Message
from agent_memory.cursor import Cursor
from agent_memory.readers._common import blocks_text, dumps, is_quiet, iso, read_new_jsonl

HARNESS = "codex"
_INJECTED = ("<environment_context>", "<user_instructions>", "# AGENTS.md instructions")
_UUID = re.compile(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}|[^-]+)$")


def _file_session_id(stem: str) -> str:
    m = _UUID.search(stem.removeprefix("rollout-"))
    return m.group(1) if m else stem


def _content_text(content) -> str:
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content
                         if isinstance(b, dict) and b.get("type") in ("input_text", "output_text", "text"))
    return blocks_text(content)


def read_new(source_root: Path, cursor: Cursor, now: float, quiet_hours: int) -> Iterator[Message]:
    for path in sorted(Path(source_root).rglob("rollout-*.jsonl")):
        st = path.stat()
        if not is_quiet(st.st_mtime, now, quiet_hours):
            continue
        key = f"{HARNESS}:{path}"
        state = cursor.get(key)
        offset = state.get("offset", 0)
        if st.st_size < offset:
            state, offset = {}, 0
        if offset >= st.st_size:
            continue
        objs, new_offset = read_new_jsonl(path, offset)
        seq = state.get("seq", 0)
        started_at = state.get("started_at", "")
        sid = state.get("session_id") or _file_session_id(path.stem)
        cwd = state.get("cwd", "")
        names: dict[str, str] = {}
        for o in objs:
            if not isinstance(o, dict):
                continue
            wrapped = isinstance(o.get("payload"), dict)
            p = o["payload"] if wrapped else o
            t = o.get("type") if wrapped else None
            if t == "session_meta" or (not wrapped and "id" in o and "type" not in o):
                sid = p.get("id") or sid
                cwd = p.get("cwd") or cwd
                started_at = started_at or iso(p.get("timestamp") or o.get("timestamp"))
                continue
            if wrapped and t != "response_item":
                continue
            kind = p.get("type")
            ts = iso(o.get("timestamp"))
            started_at = started_at or ts

            def mk(r, text="", **kw):
                nonlocal seq
                msg = Message(HARNESS, sid, cwd, started_at, ts, seq, r, text, source_path=str(path), **kw)
                seq += 1
                return msg

            if kind == "message":
                text = _content_text(p.get("content"))
                role = p.get("role")
                if role in ("user", "assistant") and text.strip() and not text.lstrip().startswith(_INJECTED):
                    yield mk(role, text)
            elif kind in ("function_call", "custom_tool_call", "local_shell_call"):
                name = p.get("name") or "local_shell"
                names[p.get("call_id", "")] = name
                args = p.get("arguments") if kind == "function_call" else p.get("input") if kind == "custom_tool_call" else p.get("action")
                yield mk("tool_use", tool_name=name, tool_input=dumps(args))
            elif kind in ("function_call_output", "custom_tool_call_output"):
                out = p.get("output")
                text = out if isinstance(out, str) else _content_text(out) or dumps(out)
                yield mk("tool_result", tool_name=p.get("name") or names.get(p.get("call_id", "")), tool_output=text)
        cursor.set(key, {"offset": new_offset, "size": st.st_size, "seq": seq, "started_at": started_at,
                         "session_id": sid, "cwd": cwd})
