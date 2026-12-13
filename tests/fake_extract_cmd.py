"""Fake extract_cmd: prints canned output for the session named on the `SESSION:` line of the prompt.

FAKE_DIR/<session_id>.txt holds the reply (default reply: `VERDICT: NONE`). Every call appends
`<session_id> PKM_BATCH=<value>` to FAKE_DIR/calls.log.
"""
import os
import re
import sys
from pathlib import Path

prompt = sys.argv[-1]
m = re.search(r"^SESSION: (\S+)", prompt, re.M)
sid = m.group(1) if m else "unknown"
d = Path(os.environ["FAKE_DIR"])
with open(d / "calls.log", "a") as fh:
    fh.write(f"{sid} PKM_BATCH={os.environ.get('PKM_BATCH')}\n")
reply = d / f"{sid}.txt"
print(reply.read_text() if reply.exists() else "VERDICT: NONE")
