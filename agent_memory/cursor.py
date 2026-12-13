"""Per-source cursor state in .state/cursors.json."""
from __future__ import annotations

import json
from pathlib import Path


class Cursor:
    def __init__(self, root: Path, autosave: bool = True):
        self.autosave = autosave
        self.path = Path(root) / ".state" / "cursors.json"
        self._data: dict[str, dict] = {}
        if self.path.exists():
            self._data = json.loads(self.path.read_text() or "{}")

    def get(self, source_key: str) -> dict:
        return dict(self._data.get(source_key, {}))

    def set(self, source_key: str, state: dict) -> None:
        self._data[source_key] = state
        if self.autosave:
            self.save()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data))
        tmp.replace(self.path)

    def snapshot(self) -> dict:
        return json.loads(json.dumps(self._data))

    def restore(self, snap: dict) -> None:
        """Discard in-memory changes (used when a harness fails mid-read)."""
        self._data = snap
