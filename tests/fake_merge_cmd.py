"""Fake merge_cmd. Reads the prompt on stdin, logs the call, then performs FAKE_DIR/plan.json:
{"write": {"<path relative to cwd, or absolute>": "<content>"}, "reply": "<stdout text>"}.
cwd is where the real claude would run (gold/)."""
import json
import os
import sys
from pathlib import Path

prompt = sys.stdin.read()
d = Path(os.environ["FAKE_DIR"])
with open(d / "calls.log", "a") as fh:
    fh.write(f"PKM_BATCH={os.environ.get('PKM_BATCH')} ANTHROPIC_API_KEY={'set' if 'ANTHROPIC_API_KEY' in os.environ else 'unset'} cwd={os.getcwd()}\n")
(d / "last_prompt.txt").write_text(prompt)
plan = json.loads((d / "plan.json").read_text()) if (d / "plan.json").exists() else {}
for path, content in plan.get("write", {}).items():
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content)
print(plan.get("reply", "DONE"))
