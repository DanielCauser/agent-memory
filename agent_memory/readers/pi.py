"""pi reader over ~/.pi/agent/sessions/<cwd-slug>/*.jsonl (read-only).

On-disk shape, one JSON object per line:

  {type:"session", version:3, id, timestamp, cwd}                 first line of every file
  {type:"model_change"|"thinking_level_change"|"context_edit"|"custom", ...}   noise, skipped
  {type:"message", id, parentId, timestamp, message:{role, content, ...}} where role is
    "system"      content is "" plus a `sections` blob (huge prompt) -> skipped
    "user"        content: [ {type:"text",text} ]
    "assistant"   content: [ {type:"text"} | {type:"thinking"} |
                             {type:"toolCall", id, name, arguments:{...}} ]
    "toolResult"  toolCallId, toolName, content: [ {type:"text",text} ]
Directory name is the cwd with "/" turned into "-" and wrapped in "--" (lossy); the session
line's `cwd` is authoritative and the slug decode is a fallback.

Mapping: user -> "user"; assistant text -> "assistant" (blank text dropped); toolCall ->
"tool_use"; toolResult -> "tool_result". Thinking and system rows are dropped.
Cursor state per file: {offset, size, seq, started_at, session_id, cwd}.
"""
from __future__ import annotations

from pathlib import Path
from typing import Iterator

from agent_memory.bronze import Message
from agent_memory.cursor import Cursor
from agent_memory.readers._common import blocks_text, dumps, is_quiet, iso, read_new_jsonl

HARNESS = "pi"


def _decode_slug(name: str) -> str:
    return "/" + name.strip("-").replace("-", "/")


def read_new(source_root: Path, cursor: Cursor, now: float, quiet_hours: int) -> Iterator[Message]:
    source_root = Path(source_root)
    for path in sorted(source_root.glob("*/*.jsonl")):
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
        sid = state.get("session_id", path.stem)
        cwd = state.get("cwd") or _decode_slug(path.parent.name)
        for o in objs:
            t = o.get("type")
            if t == "session":
                sid = o.get("id", sid)
                cwd = o.get("cwd") or cwd
                started_at = started_at or iso(o.get("timestamp"))
                continue
            if t != "message":
                continue
            m = o.get("message") or {}
            role = m.get("role")
            ts = iso(o.get("timestamp"))
            started_at = started_at or ts

            def mk(r, text="", **kw):
                nonlocal seq
                msg = Message(HARNESS, sid, cwd, started_at, ts, seq, r, text, source_path=str(path), **kw)
                seq += 1
                return msg

            if role == "user":
                text = blocks_text(m.get("content"))
                if text.strip():
                    yield mk("user", text)
            elif role == "assistant":
                for b in m.get("content") or []:
                    if b.get("type") == "text" and b.get("text", "").strip():
                        yield mk("assistant", b["text"])
                    elif b.get("type") == "toolCall":
                        yield mk("tool_use", tool_name=b.get("name"), tool_input=dumps(b.get("arguments")))
            elif role == "toolResult":
                yield mk("tool_result", tool_name=m.get("toolName"), tool_output=blocks_text(m.get("content")))
        cursor.set(key, {"offset": new_offset, "size": st.st_size, "seq": seq, "started_at": started_at,
                         "session_id": sid, "cwd": cwd})
