"""Read and write guides.json, config.json and per-guide metadata."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

SITES = ("maxroll", "mobalytics", "icy-veins", "poe-vault", "poe-forum", "other")
STATUSES = ("active", "paused")


def load_json(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with tmp.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    tmp.replace(path)


def load_guides(path: Path) -> list[dict[str, Any]]:
    data = load_json(path, {"guides": []})
    guides = data.get("guides", data if isinstance(data, list) else [])
    return list(guides)


def save_guides(path: Path, guides: list[dict[str, Any]]) -> None:
    save_json(path, {"guides": guides})


def find_guide(guides: list[dict[str, Any]], guide_id: str) -> dict[str, Any] | None:
    for item in guides:
        if item.get("id") == guide_id:
            return item
    return None


def load_translator_config(path: Path) -> dict[str, Any]:
    defaults = {
        "base_url": "http://localhost:11434/v1",
        "model": "qwen2.5:14b",
        "api_key": "",
        "timeout": 120,
        "temperature": 0.2,
    }
    data = load_json(path, {})
    defaults.update(data or {})
    return defaults


def backup_file(path: Path) -> Path | None:
    if not path.is_file():
        return None
    bak = path.with_name(path.name + ".bak")
    bak.write_bytes(path.read_bytes())
    return bak
