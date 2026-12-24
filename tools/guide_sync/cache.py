"""Shared translation cache keyed by block SHA-256."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from store import load_json, save_json


class TranslationCache:
    def __init__(self, path: Path) -> None:
        self.path = path
        data = load_json(path, {"version": 1, "entries": {}})
        self.entries: dict[str, Any] = dict(data.get("entries") or {})
        self.dirty = False

    def get(self, digest: str) -> str | None:
        item = self.entries.get(digest)
        if isinstance(item, dict):
            return item.get("dst")
        if isinstance(item, str):
            return item
        return None

    def put(self, digest: str, source: str, translated: str, model: str) -> None:
        self.entries[digest] = {"src": source, "dst": translated, "model": model}
        self.dirty = True

    def save(self) -> None:
        if not self.dirty and self.path.is_file():
            return
        save_json(self.path, {"version": 1, "entries": self.entries})
        self.dirty = False
