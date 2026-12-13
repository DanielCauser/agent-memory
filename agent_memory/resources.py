"""Packaged data files (prompts, rubric, templates) under agent_memory/data."""
from importlib import resources


def data_text(name: str) -> str:
    """Read agent_memory/data/<name>; name may contain '/', e.g. "prompts/merge.md"."""
    node = resources.files("agent_memory.data")
    for part in name.split("/"):
        node = node / part
    return node.read_text(encoding="utf-8")
