"""Resolve repository and module paths."""

from __future__ import annotations

import os
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent


def repo_root(explicit: str | os.PathLike[str] | None = None) -> Path:
    if explicit:
        return Path(explicit).resolve()
    env = os.environ.get("GUIDE_SYNC_ROOT")
    if env:
        return Path(env).resolve()
    here = PACKAGE_DIR
    for candidate in [here, *here.parents]:
        if (candidate / "src" / "L10n" / "ru_exact.tsv").is_file():
            return candidate
    raise FileNotFoundError("Cannot find repo root with src/L10n/ru_exact.tsv")


def l10n_exact(root: Path) -> Path:
    return root / "src" / "L10n" / "ru_exact.tsv"


def l10n_stats(root: Path) -> Path:
    return root / "src" / "L10n" / "ru_stats.tsv"


def guides_config(root: Path) -> Path:
    override = os.environ.get("GUIDE_SYNC_GUIDES")
    if override:
        return Path(override)
    local = root / "tools" / "guide_sync" / "guides.json"
    if local.is_file():
        return local
    return PACKAGE_DIR / "guides.json"


def translator_config(root: Path) -> Path:
    override = os.environ.get("GUIDE_SYNC_CONFIG")
    if override:
        return Path(override)
    local = root / "tools" / "guide_sync" / "config.json"
    if local.is_file():
        return local
    return PACKAGE_DIR / "config.json"


def cache_path(root: Path) -> Path:
    override = os.environ.get("GUIDE_SYNC_CACHE")
    if override:
        return Path(override)
    return root / "tools" / "guide_sync" / "translation_cache.json"


def guide_dir(root: Path, guide_id: str) -> Path:
    return root / "src" / "Data" / "Guides" / guide_id
