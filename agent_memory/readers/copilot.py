"""Copilot CLI reader over ~/.copilot/session-state/<uuid>/events.jsonl (read-only).

On-disk shape. Many session dirs hold only workspace.yaml and no events.jsonl; they are skipped.
events.jsonl is one JSON event per line {type, data, id, timestamp, parentId}:

  session.start          data:{sessionId, startTime, context:{cwd, gitRoot, branch}}
  user.message           data:{content, transformedContent, ...}   (content = what the user typed)
  assistant.message      data:{messageId, content, toolRequests:[{toolCallId,name,arguments}],
                               parentToolCallId?}   parentToolCallId set => subagent output
  tool.execution_start   data:{toolCallId, toolName, arguments, parentToolCallId?}
  tool.execution_complete data:{toolCallId, success, result:{content, detailedContent?}|null}
  session.resume         data:{context:{cwd}}   (cwd may change on resume; ignored)
  everything else (usage, mode, permission, hook, skill, instruction, system.message ...) skipped.

~/.copilot/session-store.db (SQLite: sessions, turns, checkpoints...) holds only 4 sessions /
6 turns and every one of them also has an events.jsonl, so it is NOT read (no new information).

Mapping: user.message -> "user"; assistant.message non-empty content -> "assistant" (toolRequests
are ignored; tool.execution_start gives the single "tool_use" row); tool.execution_complete ->
"tool_result". Rows with parentToolCallId get the "sidechain:" role prefix.
One session per uuid dir; session_id = dir name. project_dir = session.start context.cwd,
falling back to workspace.yaml `cwd:`. Cursor state per dir: {offset, size, seq, started_at, cwd, tools}.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Iterator

from agent_memory.bronze import Message
from agent_memory.cursor import Cursor
from agent_memory.readers._common import dumps, is_quiet, iso, read_new_jsonl

HARNESS = "copilot"


def _yaml_cwd(d: Path) -> str:
    try:
        m = re.search(r"^cwd:\s*(.+)$", (d / "workspace.yaml").read_text(), re.M)
        return m.group(1).strip() if m else ""
    except OSError:
        return ""


def _result_text(result) -> str:
    if not isinstance(result, dict):
        return ""
    c = result.get("content")
    return c if isinstance(c, str) else dumps(c) if c is not None else ""


def read_new(source_root: Path, cursor: Cursor, now: float, quiet_hours: int) -> Iterator[Message]:
    source_root = Path(source_root)
    for d in sorted(p for p in source_root.iterdir() if p.is_dir()):
        path = d / "events.jsonl"
        if not path.exists():
            continue
        st = path.stat()
        if not is_quiet(st.st_mtime, now, quiet_hours):
            continue
        key = f"{HARNESS}:{d.name}"
        state = cursor.get(key)
        offset = state.get("offset", 0)
        if st.st_size < offset:
            state, offset = {}, 0
        if offset >= st.st_size:
            continue
        objs, new_offset = read_new_jsonl(path, offset)
        seq = state.get("seq", 0)
        started_at = state.get("started_at", "")
        cwd = state.get("cwd") or _yaml_cwd(d)
        tools: dict = state.get("tools", {})
        sid = d.name
        for o in objs:
            t, data, ts = o.get("type"), o.get("data") or {}, iso(o.get("timestamp"))
            if t == "session.start":
                started_at = started_at or iso(data.get("startTime")) or ts
                cwd = (data.get("context") or {}).get("cwd") or cwd
                continue
            started_at = started_at or ts
            side = "sidechain:" if data.get("parentToolCallId") else ""

            def mk(role, text="", **kw):
                nonlocal seq
                m = Message(HARNESS, sid, cwd, started_at, ts, seq, side + role, text,
                            source_path=str(path), **kw)
                seq += 1
                return m

            if t == "user.message":
                if str(data.get("content", "")).strip():
                    yield mk("user", data["content"])
            elif t == "assistant.message":
                if str(data.get("content", "")).strip():
                    yield mk("assistant", data["content"])
            elif t == "tool.execution_start":
                tools[data.get("toolCallId")] = data.get("toolName")
                if len(tools) > 200:
                    tools.pop(next(iter(tools)))
                yield mk("tool_use", tool_name=data.get("toolName"), tool_input=dumps(data.get("arguments")))
            elif t == "tool.execution_complete":
                yield mk("tool_result", tool_name=tools.get(data.get("toolCallId")),
                         tool_output=_result_text(data.get("result")))
        cursor.set(key, {"offset": new_offset, "size": st.st_size, "seq": seq, "started_at": started_at,
                         "cwd": cwd, "tools": tools})
