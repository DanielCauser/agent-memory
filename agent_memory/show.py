"""pkm show: print one visible note exactly as stored."""
from __future__ import annotations

from pathlib import Path

import yaml

from agent_memory.notes import is_visible
from agent_memory.okf import parse_front


class NoteNotFound(Exception):
    """Missing, hidden or outside the vault. One error, so a hidden note looks like a missing one."""


def _front(text: str) -> dict:
    try:
        return parse_front(text)
    except (ValueError, yaml.YAMLError):
        return {}


def read_note(gold: Path, rel: str, personal: bool = False) -> str:
    if not rel or Path(rel).is_absolute():
        raise NoteNotFound(rel)
    base = gold.resolve()
    target = (gold / rel).resolve()
    try:
        resolved_parts = target.relative_to(base).parts
    except ValueError:
        raise NoteNotFound(rel) from None
    given = Path(rel).parts
    if not target.is_file() or Path(rel).suffix != ".md" or target.suffix != ".md":
        raise NoteNotFound(rel)  # recall only returns .md files, so show does too
    try:
        text = target.read_text()
    except (OSError, UnicodeDecodeError):
        raise NoteNotFound(rel) from None
    fm = _front(text)
    if not (is_visible(given, fm, personal) and is_visible(resolved_parts, fm, personal)):
        raise NoteNotFound(rel)
    return text
