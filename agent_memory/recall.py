"""pkm recall: ranked lookup over the gold vault (pure-Python text match)."""
from __future__ import annotations

import os
import re
import shlex
from datetime import date
from pathlib import Path

import yaml

from agent_memory.notes import Note, clip, load_notes, log_usage, recency


STOP = {"the", "and", "for", "what", "am", "on", "with", "how", "my", "are", "is", "working"}
CATEGORIES = {"project": "project", "projects": "project", "correction": "correction",
              "corrections": "correction", "info": "info", "preference": "preference",
              "preferences": "preference"}


def _tokens(q: str) -> list[str]:
    return [t for t in re.findall(r"[\w.+-]+", q.lower()) if len(t) >= 3 and t not in STOP]


def _score(n: Note, tokens: list[str]) -> float:
    s = 0.0
    trig, app = n.values("triggers"), n.tags()
    title, hay = n.title.lower(), f"{n.title}\n{n.body}".lower()
    desc = " ".join(str(n.fm.get("description") or "").split()).lower()  # frontmatter only, not the body fallback
    for t in tokens:
        if any(t in v or v in t for v in trig if v):
            s += 4
        if any(t in v or v in t for v in app if v):
            s += 3
        if t in title or t in desc:
            s += 2
        elif t in hay:
            s += 1
        if CATEGORIES.get(t) == n.category():
            s += 2
    return s


def rank(query: str, gold: Path, personal: bool = False) -> list[tuple[float, Note]]:
    """Every matching note, best first. Side-effect free (no usage logging); used by eval."""
    tokens = _tokens(query)
    scored = [(s, n) for n in load_notes(gold, personal) if tokens and (s := _score(n, tokens)) > 0]
    scored.sort(key=lambda t: (-t[0], -recency(t[1]), t[1].rel))
    return scored


def format_block(n: Note, desc_limit: int | None = None, title_limit: int | None = None,
                 triggers_keep: int | None = None, tags_keep: int | None = None) -> str:
    """One recall match as a YAML list item. Keys with no value are left out. Ends with a newline."""
    title, desc = n.title, " ".join(n.description.split())
    if title_limit is not None:
        title = clip(title, title_limit)
    if desc_limit is not None:
        desc = clip(desc, desc_limit)
    day = recency(n)
    fields = {"path": n.rel, "title": title, "description": desc, "category": n.category(),
              "tags": n.tags()[:tags_keep], "triggers": n.values("triggers")[:triggers_keep],
              "updated": date.fromordinal(day) if day else None}
    block = {k: v for k, v in fields.items() if v not in (None, "", [])}
    return yaml.safe_dump([block], sort_keys=False, default_flow_style=None, allow_unicode=True, width=10**6)


def _largest(fits, hi: int) -> int:
    """Largest limit in [0, hi] with fits(limit), or -1. fits is true for small limits, false for large."""
    lo, best = 0, -1
    while lo <= hi:
        mid = (lo + hi) // 2
        if fits(mid):
            best, lo = mid, mid + 1
        else:
            hi = mid - 1
    return best


def fit_block(n: Note, budget: int) -> str:
    """The block, trimmed to the budget if needed: description, then title, then triggers, then tags.
    The path is never cut."""
    if len(format_block(n)) <= budget:
        return format_block(n)
    steps = [("desc_limit", len(n.description), {}),
             ("title_limit", len(n.title), {"desc_limit": 0}),
             ("triggers_keep", len(n.values("triggers")), {"desc_limit": 0, "title_limit": 0}),
             ("tags_keep", len(n.tags()), {"desc_limit": 0, "title_limit": 0, "triggers_keep": 0})]
    for name, hi, fixed in steps:
        k = _largest(lambda k: len(format_block(n, **fixed, **{name: k})) <= budget, hi)
        if k >= 0:
            return format_block(n, **fixed, **{name: k})
    return format_block(n, desc_limit=0, title_limit=0, triggers_keep=0, tags_keep=0)


def build_pages(notes: list[Note], budget: int = 1500) -> list[list[Note]]:
    """Pack notes into pages in rank order. No gaps; every page holds at least one note."""
    pages: list[list[Note]] = []
    cur: list[Note] = []
    used = 0
    for n in notes:
        size = len(format_block(n))
        if cur and used + size > budget:
            pages.append(cur)
            cur, used = [], 0
        cur.append(n)
        used += size
    if cur:
        pages.append(cur)
    return pages


def recall(query: str, gold: Path, personal: bool = False, page: int = 1,
           root_flag: str | None = None, max_chars: int = 1500) -> str:
    hits = [n for _, n in rank(query, gold, personal)]
    pages = build_pages(hits, max_chars)
    shown = pages[page - 1] if 1 <= page <= len(pages) else []
    log_usage(gold.parent, cmd="recall", page=page, cwd=os.getcwd(), query=query, notes=[n.rel for n in shown])
    if not hits:
        return ""
    if not shown:
        return f"no matches on page {page} ({len(pages)} pages, {len(hits)} matches)"
    footer = f"page {page} of {len(pages)} ({len(hits)} matches)"
    if page < len(pages):
        opts = [*(["--personal"] if personal else []), "--page", str(page + 1)]
        tail = [*opts, "--", query] if query.startswith("-") else [query, *opts]
        argv = ["pkm", *(["--root", root_flag] if root_flag else []), "recall", *tail]
        footer += f" - next: {shlex.join(argv)}"
    return "".join(fit_block(n, max_chars) for n in shown) + "\n" + footer
