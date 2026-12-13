from agent_memory.prefilter import chunks, session_text


def row(seq, role, text="", tool_name=None, tool_output=None):
    return {"seq": seq, "role": role, "text": text, "tool_name": tool_name, "tool_output": tool_output}


def test_sessionText_dropsToolOutput():
    rows = [
        row(0, "user", "please run the build"),
        row(1, "tool_use", "", tool_name="Bash"),
        row(2, "tool_result", "SECRET-BUILD-LOG-LINE " * 50, tool_name="Bash", tool_output="HUGE OUTPUT"),
        row(3, "assistant", "build finished"),
        row(4, "sidechain:assistant", "subagent chatter"),
    ]
    out = session_text(rows)
    assert "[0] user: please run the build" in out
    assert "[1] [tool: Bash]" in out
    assert "[3] assistant: build finished" in out
    assert "SECRET-BUILD-LOG-LINE" not in out
    assert "HUGE OUTPUT" not in out
    assert "subagent chatter" not in out


def test_chunks_overlapAndLimit():
    text = "\n".join(f"line {i:04d} " + "x" * 40 for i in range(400))
    cs = chunks(text, max_chars=2000, overlap=200)
    assert len(cs) > 3
    assert all(len(c) <= 2000 for c in cs)
    for a, b in zip(cs, cs[1:]):
        assert a[-200:] == b[:200]
    assert cs[0].startswith("line 0000")
    assert cs[-1].endswith(text[-20:])


def test_chunks_shortTextSingleChunk():
    assert chunks("short text", max_chars=6000, overlap=500) == ["short text"]
    assert chunks("") == []
