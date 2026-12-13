"""Configuration loader. Root honours PKM_ROOT."""
from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Config:
    root: Path
    scope_map: dict[str, str] = field(default_factory=dict)
    default_scope: str = "work"
    extract_cmd: str = "pi -p"
    merge_cmd: str = "claude -p --model sonnet"
    quiet_hours: int = 2
    backfill_days: int = 60
    max_chars: int = 45000
    min_user_messages: int = 3
    max_merge_batches: int = 2
    projects_registry: str = ""


def load_config(root: Path | None = None) -> Config:
    if root is None:
        env = os.environ.get("PKM_ROOT")
        root = Path(env) if env else Path(__file__).resolve().parent.parent
    root = Path(root)
    data: dict = {}
    path = root / "config.toml"
    if path.exists():
        data = tomllib.loads(path.read_text())
    fields = {k: v for k, v in data.items() if k in Config.__dataclass_fields__ and k != "root"}
    if "scope_map" in fields:  # allow "~/Personal" style prefixes
        fields["scope_map"] = {os.path.expanduser(k): v for k, v in fields["scope_map"].items()}
    return Config(root=root, **fields)
