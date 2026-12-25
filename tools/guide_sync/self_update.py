"""Update guide_sync.exe from GitHub Releases of dimonfure/RuPathOfBuilding-PoE2.

Safe to call offline or when the fork has no release yet: those cases return a
status payload and leave the installed executable untouched.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Callable

from paths import PACKAGE_DIR, repo_root

FORK_REPO = "dimonfure/RuPathOfBuilding-PoE2"
EXE_NAME = "guide_sync.exe"
SHA_NAME = "guide_sync.exe.sha256"
USER_AGENT = "PathOfBuilding-PoE2-RU-guide-sync"
LATEST_URL = f"https://api.github.com/repos/{FORK_REPO}/releases/latest"
RELEASES_URL = f"https://api.github.com/repos/{FORK_REPO}/releases"

UrlOpen = Callable[..., Any]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def parse_sha256_text(text: str) -> str | None:
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        token = line.split()[0].lower()
        if len(token) == 64 and all(ch in "0123456789abcdef" for ch in token):
            return token
    return None


def default_exe_path(root: Path | None = None) -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve()
    base = Path(root) if root else repo_root()
    candidates = (
        base / "tools" / "guide_sync" / EXE_NAME,
        base / EXE_NAME,
        PACKAGE_DIR / EXE_NAME,
    )
    for path in candidates:
        if path.is_file():
            return path
    return base / "tools" / "guide_sync" / EXE_NAME


def _request(url: str, opener: UrlOpen | None = None, timeout: float = 20.0) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/octet-stream"})
    open_fn = opener or urllib.request.urlopen
    with open_fn(req, timeout=timeout) as resp:
        return resp.read()


def _load_json(url: str, opener: UrlOpen | None = None) -> Any:
    payload = _request(url, opener=opener)
    return json.loads(payload.decode("utf-8"))


def _asset_map(release: dict) -> dict[str, dict]:
    assets = {}
    for item in release.get("assets") or []:
        name = item.get("name")
        if name:
            assets[name] = item
    return assets


def find_release_with_exe(opener: UrlOpen | None = None) -> dict | None:
    """Return the newest release that publishes guide_sync.exe, or None."""
    try:
        latest = _load_json(LATEST_URL, opener=opener)
        if isinstance(latest, dict) and EXE_NAME in _asset_map(latest):
            return latest
    except urllib.error.HTTPError as exc:
        if exc.code not in (403, 404):
            raise
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError):
        raise

    try:
        releases = _load_json(RELEASES_URL, opener=opener)
    except urllib.error.HTTPError as exc:
        if exc.code in (403, 404):
            return None
        raise
    if not isinstance(releases, list):
        return None
    for release in releases:
        if isinstance(release, dict) and EXE_NAME in _asset_map(release):
            return release
    return None


def _download_url(asset: dict) -> str:
    url = asset.get("browser_download_url") or asset.get("url")
    if not url:
        raise RuntimeError("Release asset has no download URL")
    return url


def inspect_update(
    dest: Path | None = None,
    opener: UrlOpen | None = None,
    root: Path | None = None,
) -> dict:
    """Compare the local exe with the latest GitHub Release. Never writes files."""
    dest = Path(dest) if dest else default_exe_path(root)
    result = {
        "ok": True,
        "available": False,
        "updated": False,
        "path": str(dest),
        "local_sha256": sha256_file(dest) if dest.is_file() else None,
        "remote_sha256": None,
        "version": None,
        "reason": None,
    }
    try:
        release = find_release_with_exe(opener=opener)
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        result["ok"] = True
        result["reason"] = f"offline or GitHub unavailable: {exc}"
        return result
    if not release:
        result["reason"] = "no GitHub release with guide_sync.exe"
        return result

    assets = _asset_map(release)
    result["version"] = release.get("tag_name") or release.get("name")
    sha_asset = assets.get(SHA_NAME)
    remote_hash = None
    if sha_asset:
        try:
            remote_hash = parse_sha256_text(_request(_download_url(sha_asset), opener=opener).decode("utf-8", "replace"))
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError) as exc:
            result["reason"] = f"could not download {SHA_NAME}: {exc}"
            return result
    if not remote_hash:
        result["reason"] = f"release {result['version']} has no valid {SHA_NAME}"
        return result
    result["remote_sha256"] = remote_hash
    if result["local_sha256"] == remote_hash:
        result["reason"] = "already up to date"
        return result
    result["available"] = True
    result["reason"] = "update available" if dest.is_file() else "guide_sync.exe is missing"
    result["exe_url"] = _download_url(assets[EXE_NAME])
    return result


def _replace_with_backup(dest: Path, data: bytes) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix="guide_sync.", suffix=".tmp", dir=str(dest.parent))
    tmp_path = Path(tmp_name)
    backup = dest.with_name(dest.name + ".bak")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        if dest.is_file():
            if backup.exists():
                backup.unlink()
            shutil.copy2(dest, backup)
        os.replace(tmp_path, dest)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink()
        if backup.is_file() and (not dest.is_file() or sha256_file(dest) != sha256_file(backup)):
            shutil.copy2(backup, dest)
        raise


def apply_update(
    dest: Path | None = None,
    opener: UrlOpen | None = None,
    root: Path | None = None,
    check_only: bool = False,
) -> dict:
    info = inspect_update(dest=dest, opener=opener, root=root)
    if check_only or not info.get("available"):
        return info
    dest = Path(info["path"])
    expected = info["remote_sha256"]
    try:
        data = _request(info["exe_url"], opener=opener, timeout=60.0)
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError) as exc:
        info["ok"] = False
        info["available"] = True
        info["reason"] = f"download failed: {exc}"
        return info
    actual = sha256_bytes(data)
    if actual != expected:
        info["ok"] = False
        info["reason"] = f"hash mismatch: got {actual}, expected {expected}"
        return info
    try:
        _replace_with_backup(dest, data)
    except OSError as exc:
        info["ok"] = False
        info["reason"] = f"could not replace {dest}: {exc}"
        return info
    sidecar = dest.with_name(SHA_NAME)
    sidecar.write_text(expected + "  " + EXE_NAME + "\n", encoding="utf-8")
    info["updated"] = True
    info["available"] = False
    info["local_sha256"] = expected
    info["reason"] = "updated"
    return info
