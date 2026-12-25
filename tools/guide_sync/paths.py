"""Resolve repository, module and user-data paths."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent

_DATA_DIR: Path | None = None

LEGACY_FILES = (
    "guides.json",
    "config.json",
    "translation_cache.json",
    ".progress.txt",
    ".paste.txt",
    "sync.log",
)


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


def set_data_dir(path: str | os.PathLike[str] | None) -> None:
    global _DATA_DIR
    _DATA_DIR = Path(path).resolve() if path else None


def data_dir() -> Path | None:
    if _DATA_DIR:
        return _DATA_DIR
    env = os.environ.get("GUIDE_SYNC_DATA_DIR")
    if env:
        return Path(env).resolve()
    return None


def l10n_exact(root: Path) -> Path:
    return root / "src" / "L10n" / "ru_exact.tsv"


def l10n_stats(root: Path) -> Path:
    return root / "src" / "L10n" / "ru_stats.tsv"


def example_config() -> Path:
    local = PACKAGE_DIR / "config.example.json"
    if local.is_file():
        return local
    return PACKAGE_DIR / "config.json"


def guides_config(root: Path) -> Path:
    override = os.environ.get("GUIDE_SYNC_GUIDES")
    if override:
        return Path(override)
    user = data_dir()
    if user:
        return user / "guides.json"
    return root / "tools" / "guide_sync" / "guides.json"


def translator_config(root: Path) -> Path:
    override = os.environ.get("GUIDE_SYNC_CONFIG")
    if override:
        return Path(override)
    user = data_dir()
    if user:
        return user / "config.json"
    local = root / "tools" / "guide_sync" / "config.json"
    if local.is_file():
        return local
    return example_config()


def cache_path(root: Path) -> Path:
    override = os.environ.get("GUIDE_SYNC_CACHE")
    if override:
        return Path(override)
    user = data_dir()
    if user:
        return user / "translation_cache.json"
    return root / "tools" / "guide_sync" / "translation_cache.json"


def guide_dir(root: Path, guide_id: str) -> Path:
    user = data_dir()
    if user:
        return user / "guides" / guide_id
    return root / "src" / "Data" / "Guides" / guide_id


def extension_template_dir(root: Path | None = None) -> Path:
    """Manifest V3 template. PyInstaller unpacks --add-data files under sys._MEIPASS."""
    candidates = []
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        candidates.append(Path(bundle) / "extension")
    candidates.append(PACKAGE_DIR / "extension")
    if root is not None:
        candidates.append(root / "tools" / "guide_sync" / "extension")
    for candidate in candidates:
        if (candidate / "manifest.json").is_file():
            return candidate
    raise FileNotFoundError("Browser extension template not found (tools/guide_sync/extension)")


def live_dir(root: Path) -> Path:
    user = data_dir()
    if user:
        return user
    return root / "tools" / "guide_sync"


def browser_extension_dir(root: Path) -> Path:
    return live_dir(root) / "browser_extension"


def browser_profile_dir(root: Path) -> Path:
    return live_dir(root) / "browser_profile"


def progress_path() -> Path:
    user = data_dir()
    if user:
        return user / ".progress.txt"
    return PACKAGE_DIR / ".progress.txt"


def _copy_if_missing(src: Path, dest: Path) -> None:
    if not src.exists() or dest.exists():
        return
    dest.parent.mkdir(parents=True, exist_ok=True)
    if src.is_dir():
        shutil.copytree(src, dest)
    else:
        shutil.copy2(src, dest)


def migrate_legacy_data(root: Path) -> None:
    """Copy repo-side guide data into --data-dir once, without overwriting newer files."""
    user = data_dir()
    if not user:
        return
    user.mkdir(parents=True, exist_ok=True)
    marker = user / ".migrated-from-repo"
    if marker.is_file():
        return
    legacy_mod = root / "tools" / "guide_sync"
    for name in LEGACY_FILES:
        _copy_if_missing(legacy_mod / name, user / name)
    if not (user / "config.json").is_file():
        example = example_config()
        if example.is_file():
            shutil.copy2(example, user / "config.json")
    legacy_guides = root / "src" / "Data" / "Guides"
    if legacy_guides.is_dir():
        dest_guides = user / "guides"
        dest_guides.mkdir(parents=True, exist_ok=True)
        for child in legacy_guides.iterdir():
            if child.name in {".gitkeep", ".migrated-from-repo"}:
                continue
            _copy_if_missing(child, dest_guides / child.name)
    marker.write_text("migrated\n", encoding="utf-8")
