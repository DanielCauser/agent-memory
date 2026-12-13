"""Configuration loader. Vault root: --root flag, then PKM_ROOT, then ~/.agent-memory."""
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
    model_health_url: str = ""
    allowed_remotes: list[str] = field(default_factory=list)


def resolve_root(flag: str | Path | None = None) -> Path:
    """Vault root: flag, then PKM_ROOT, then ~/.agent-memory. Never the code directory."""
    if flag:
        raw: str | Path = flag
    else:
        raw = os.environ.get("PKM_ROOT") or Path.home() / ".agent-memory"
    return Path(raw).expanduser().resolve()


def load_config(root: Path | None = None) -> Config:
    root = resolve_root(root)
    data: dict = {}
    path = root / "config.toml"
    if path.exists():
        data = tomllib.loads(path.read_text())
    fields = {k: v for k, v in data.items() if k in Config.__dataclass_fields__ and k != "root"}
    for table, key, target in (("extract", "cmd", "extract_cmd"), ("merge", "cmd", "merge_cmd"),
                               ("extract", "model_health_url", "model_health_url")):
        sub = data.get(table)
        if isinstance(sub, dict) and key in sub:
            fields[target] = sub[key]
    for table in ("extract", "merge"):  # tables are not Config fields
        fields.pop(table, None)
    if "scope_map" in fields:  # allow "~/Personal" style prefixes
        fields["scope_map"] = {os.path.expanduser(k): v for k, v in fields["scope_map"].items()}
    return Config(root=root, **fields)
