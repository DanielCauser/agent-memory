"""Deterministic pre-filter and chunker for extraction.

session_text keeps user and assistant text (with `[seq]` markers so evidence can cite a range),
reduces tool calls to `[tool: name]` and drops tool output bodies, sidechain (subagent) rows
and over-long messages (pasted file dumps, build logs) which keep only head and tail.
"""
from __future__ import annotations

MSG_MAX = 3000
_HEAD, _TAIL = 2000, 600


def _squash(text: str) -> str:
    text = text.strip()
    if len(text) <= MSG_MAX:
        return text
    return f"{text[:_HEAD]}\n...[{len(text) - _HEAD - _TAIL} chars omitted]...\n{text[-_TAIL:]}"


def session_text(rows: list[dict]) -> str:
    lines: list[str] = []
    for r in sorted(rows, key=lambda r: r["seq"]):
        role = r["role"]
        if role == "tool_use":
            lines.append(f"[{r['seq']}] [tool: {r.get('tool_name') or '?'}]")
        elif role in ("user", "assistant"):
            text = _squash(r.get("text") or "")
            if text:
                lines.append(f"[{r['seq']}] {role}: {text}")
    return "\n".join(lines)


def chunks(text: str, max_chars: int = 6000, overlap: int = 500) -> list[str]:
    """Split on line boundaries where possible; consecutive chunks share exactly `overlap` chars."""
    if not text:
        return []
    if len(text) <= max_chars:
        return [text]
    overlap = min(overlap, max_chars // 2)
    out: list[str] = []
    pos = 0
    while True:
        end = min(pos + max_chars, len(text))
        if end < len(text):
            nl = text.rfind("\n", pos + max_chars // 2, end)
            if nl > 0:
                end = nl + 1
        out.append(text[pos:end])
        if end >= len(text):
            return out
        pos = max(end - overlap, pos + 1)
