"""Claude Code reader over ~/.claude/projects/**/*.jsonl (read-only).

On-disk shape (observed in real sessions). One JSON object per
line; relevant `type` values are `user` and `assistant`; everything else is noise and skipped:
queue-operation, attachment, file-history-snapshot, system, last-prompt, cost-state,
api-request*, atis-latch.

  user:       {type, isSidechain, sessionId, cwd, timestamp, isMeta?, message:{role:"user",
               content: str | [ {type:"text",text} | {type:"tool_result",tool_use_id,content:str|list,
               is_error} | {type:"image"} ]}}
  assistant:  {type, ..., message:{role:"assistant", content:[ {type:"text",text} |
               {type:"thinking"} | {type:"tool_use",id,name,input:{...}} ]}}
  Every user/assistant line carries sessionId, cwd and an ISO timestamp.
  Subagent transcripts live in <project>/<session>/subagents/agent-*.jsonl with isSidechain=true
  and an `agentId`; their sessionId is the parent's.

Mapping: user text -> role "user"; assistant text -> "assistant"; tool_use -> "tool_use"
(tool_name, tool_input JSON); tool_result -> "tool_result" (tool_name via tool_use id).
Thinking and image blocks and isMeta lines are dropped. Sidechain rows get a "sidechain:" role
prefix and session_id "<sessionId>:<agentId>".
project_dir comes from `cwd`; the directory name (slashes and dots turned to dashes, lossy) is a
fallback. Cursor state per file: {offset, size, seq, started_at, tools}.
"""
from __future__ import annotations

from pathlib import Path
from typing import Iterator

from agent_memory.bronze import Message
from agent_memory.cursor import Cursor
from agent_memory.readers._common import blocks_text, dumps, is_quiet, iso, read_new_jsonl

HARNESS = "claude"


def read_new(source_root: Path, cursor: Cursor, now: float, quiet_hours: int) -> Iterator[Message]:
    source_root = Path(source_root)
    for path in sorted(source_root.glob("**/*.jsonl")):
        st = path.stat()
        if not is_quiet(st.st_mtime, now, quiet_hours):
            continue
        key = f"{HARNESS}:{path}"
        state = cursor.get(key)
        offset = state.get("offset", 0)
        if st.st_size < offset:
            state = {}
            offset = 0
        if offset >= st.st_size:
            continue
        objs, new_offset = read_new_jsonl(path, offset)
        seq = state.get("seq", 0)
        started_at = state.get("started_at", "")
        tools: dict = state.get("tools", {})
        sidechain_file = "subagents" in path.parts
        rel = path.relative_to(source_root)
        fallback_dir = rel.parts[0].replace("-", "/") if len(rel.parts) > 1 else ""
        for o in objs:
            if o.get("type") not in ("user", "assistant") or o.get("isMeta"):
                continue
            msg = o.get("message") or {}
            ts = iso(o.get("timestamp"))
            started_at = started_at or ts
            side = bool(o.get("isSidechain")) or sidechain_file
            sid = o.get("sessionId") or path.stem
            if side and o.get("agentId"):
                sid = f"{sid}:{o['agentId']}"
            prefix = "sidechain:" if side else ""
            project = o.get("cwd") or fallback_dir

            def mk(role, text="", **kw):
                nonlocal seq
                m = Message(HARNESS, sid, project, started_at, ts, seq, prefix + role, text,
                            source_path=str(path), **kw)
                seq += 1
                return m

            content = msg.get("content")
            if isinstance(content, str):
                if content.strip():
                    yield mk(msg.get("role", o["type"]), content)
                continue
            for b in content or []:
                t = b.get("type")
                if t == "text" and b.get("text", "").strip():
                    yield mk(msg.get("role", o["type"]), b["text"])
                elif t == "tool_use":
                    tools[b.get("id")] = b.get("name")
                    if len(tools) > 200:
                        tools.pop(next(iter(tools)))
                    yield mk("tool_use", tool_name=b.get("name"), tool_input=dumps(b.get("input")))
                elif t == "tool_result":
                    yield mk("tool_result", tool_name=tools.get(b.get("tool_use_id")),
                             tool_output=blocks_text(b.get("content")))
        cursor.set(key, {"offset": new_offset, "size": st.st_size, "seq": seq,
                         "started_at": started_at, "tools": tools})
