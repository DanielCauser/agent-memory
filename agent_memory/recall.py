"""pkm recall: ranked lookup over the gold vault (pure-Python text match)."""
from __future__ import annotations

import os
import re
from pathlib import Path

from agent_memory.notes import Note, load_notes, log_usage, recency, render


STOP = {"the", "and", "for", "what", "am", "on", "with", "how", "my", "are", "is", "working"}
CATEGORIES = {"project": "project", "projects": "project", "correction": "correction",
              "corrections": "correction", "info": "info", "preference": "preference",
              "preferences": "preference"}


def _tokens(q: str) -> list[str]:
    return [t for t in re.findall(r"[\w.+-]+", q.lower()) if len(t) >= 3 and t not in STOP]


def _score(n: Note, tokens: list[str]) -> float:
    s = 0.0
    trig, app = n.values("triggers"), n.values("applies_to")
    title, hay = n.title.lower(), f"{n.title}\n{n.body}".lower()
    for t in tokens:
        if any(t in v or v in t for v in trig if v):
            s += 4
        if any(t in v or v in t for v in app if v):
            s += 3
        if t in title:
            s += 2
        elif t in hay:
            s += 1
        if CATEGORIES.get(t) == str(n.fm.get("category", "")).lower():
            s += 2
    return s


def rank(query: str, gold: Path, personal: bool = False) -> list[tuple[float, Note]]:
    """Every matching note, best first. Side-effect free (no usage logging); used by eval."""
    tokens = _tokens(query)
    scored = [(s, n) for n in load_notes(gold, personal) if tokens and (s := _score(n, tokens)) > 0]
    scored.sort(key=lambda t: (-t[0], -recency(t[1]), t[1].rel))
    return scored


def recall(query: str, gold: Path, personal: bool = False, max_notes: int = 5, max_chars: int = 1500) -> str:
    hits = [n for _, n in rank(query, gold, personal)[:max_notes]]
    log_usage(gold.parent, cwd=os.getcwd(), query=query, notes=[n.rel for n in hits])
    return render(hits, max_chars)
