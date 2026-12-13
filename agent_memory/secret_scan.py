"""Secret scanner: regex rules plus exact-literal denylist."""
from __future__ import annotations

import re
import sys
from pathlib import Path

RULES: list[tuple[str, re.Pattern[str]]] = [
    ("github-pat", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{36,}\b")),
    ("gitlab-pat", re.compile(r"\bglpat-[A-Za-z0-9_\-]{20,}")),
    ("bearer", re.compile(r"\bBearer\s+[A-Za-z0-9._~+/=\-]{16,}")),
    ("aws-key", re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b")),
    ("pragma-key", re.compile(r"PRAGMA\s+key\s*=\s*(['\"])(?!<)[^'\"<>]+\1", re.I)),
    ("private-key-block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
]


def scan(text: str, denylist: list[str] | None = None) -> list[str]:
    hits = [name for name, rx in RULES if rx.search(text)]
    if denylist and any(lit and lit in text for lit in denylist):
        hits.append("denylist")
    return hits


def main(argv: list[str]) -> int:
    from agent_memory.config import load_config

    deny_file = load_config().root / ".state" / "denylist.txt"
    denylist = deny_file.read_text().splitlines() if deny_file.exists() else []
    bad = 0
    for f in argv:
        hits = scan(Path(f).read_text(errors="replace"), denylist)
        if hits:
            bad = 1
            print(f"{f}: {', '.join(hits)}")
    return bad


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
