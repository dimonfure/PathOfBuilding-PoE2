"""Export and import a translated guide as .zip, .pobguide or .json."""

from __future__ import annotations

import base64
import json
import zipfile
from pathlib import Path

from htmlguide import sanitize_html
from overlay import TRANSLATIONS_NAME
from paths import guide_dir
from store import backup_file, load_json


class PackError(RuntimeError):
    pass


def _require_guide_id(guide_id: str | None) -> str:
    if not guide_id or not str(guide_id).strip():
        raise PackError("Missing guide id")
    return str(guide_id).strip()


def _iter_asset_files(src: Path) -> list[Path]:
    assets = src / "assets"
    if not assets.is_dir():
        return []
    return [path for path in assets.rglob("*") if path.is_file()]


def export_guide(root: Path, guide_id: str, dest: Path) -> Path:
    guide_id = _require_guide_id(guide_id)
    src = guide_dir(root, guide_id)
    has_html = (src / "guide.html").is_file()
    has_map = (src / TRANSLATIONS_NAME).is_file()
    if not has_html and not has_map:
        raise PackError(f"No translated guide for {guide_id}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    suffix = dest.suffix.lower()
    if suffix == ".json":
        payload = {
            "id": guide_id,
            "meta": load_json(src / "meta.json", {}),
        }
        if has_html:
            payload["guide_html"] = (src / "guide.html").read_text(encoding="utf-8")
        if has_map:
            payload["translations"] = load_json(src / TRANSLATIONS_NAME, {})
        if (src / "guide_en.html").is_file():
            payload["guide_en_html"] = (src / "guide_en.html").read_text(encoding="utf-8")
        assets: dict[str, str] = {}
        for file in _iter_asset_files(src):
            rel = file.relative_to(src).as_posix()
            assets[rel] = base64.b64encode(file.read_bytes()).decode("ascii")
        if assets:
            payload["assets"] = assets
        dest.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return dest
    try:
        with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            if has_html:
                zf.write(src / "guide.html", "guide.html")
            if has_map:
                zf.write(src / TRANSLATIONS_NAME, TRANSLATIONS_NAME)
            if (src / "guide_en.html").is_file():
                zf.write(src / "guide_en.html", "guide_en.html")
            if (src / "meta.json").is_file():
                zf.write(src / "meta.json", "meta.json")
            for file in _iter_asset_files(src):
                zf.write(file, file.relative_to(src).as_posix())
    except OSError as exc:
        raise PackError(f"Failed to export {guide_id}: {exc}") from exc
    return dest


def _backup_imported(out: Path) -> None:
    backup_file(out / "guide.html")
    backup_file(out / "guide_en.html")
    backup_file(out / TRANSLATIONS_NAME)


def _write_translations(path: Path, data: object) -> None:
    if not isinstance(data, dict) or not isinstance(data.get("entries"), dict):
        raise PackError("Corrupted guide package: translations must contain entries")
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _write_html(path: Path, html: str) -> None:
    path.write_text(sanitize_html(html, keep_builtin_script=True), encoding="utf-8")


def _safe_zip_name(name: str) -> str | None:
    cleaned = name.replace("\\", "/").lstrip("/")
    if not cleaned or cleaned.endswith("/"):
        return None
    parts = Path(cleaned).parts
    if ".." in parts:
        return None
    if cleaned in {"guide.html", "guide_en.html", "meta.json", TRANSLATIONS_NAME}:
        return cleaned
    if cleaned.startswith("assets/"):
        return cleaned
    return None


def import_guide(root: Path, guide_id: str, src: Path) -> Path:
    guide_id = _require_guide_id(guide_id)
    if not src.is_file():
        raise PackError(f"Import file not found: {src}")
    out = guide_dir(root, guide_id)
    out.mkdir(parents=True, exist_ok=True)
    suffix = src.suffix.lower()
    try:
        if suffix == ".json":
            payload = json.loads(src.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                raise PackError("Corrupted guide package: JSON root must be an object")
            html = payload.get("guide_html")
            translations = payload.get("translations")
            has_html = isinstance(html, str) and bool(html.strip())
            if not has_html and translations is None:
                raise PackError("Corrupted guide package: missing guide_html")
            _backup_imported(out)
            if has_html:
                _write_html(out / "guide.html", html)
            if translations is not None:
                _write_translations(out / TRANSLATIONS_NAME, translations)
            english = payload.get("guide_en_html")
            if isinstance(english, str) and english.strip():
                _write_html(out / "guide_en.html", english)
            meta = payload.get("meta") or {}
            if not isinstance(meta, dict):
                raise PackError("Corrupted guide package: meta must be an object")
            (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            assets = payload.get("assets") or {}
            if assets and not isinstance(assets, dict):
                raise PackError("Corrupted guide package: assets must be an object")
            for rel, encoded in (assets or {}).items():
                safe = _safe_zip_name(str(rel))
                if not safe or not safe.startswith("assets/"):
                    continue
                dest = out / safe
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(base64.b64decode(str(encoded)))
            return out
        with zipfile.ZipFile(src, "r") as zf:
            names = zf.namelist()
            if "guide.html" not in names and TRANSLATIONS_NAME not in names:
                raise PackError("Corrupted guide package: missing guide.html")
            _backup_imported(out)
            if "guide.html" in names:
                _write_html(out / "guide.html", zf.read("guide.html").decode("utf-8"))
            if TRANSLATIONS_NAME in names:
                _write_translations(out / TRANSLATIONS_NAME, json.loads(zf.read(TRANSLATIONS_NAME).decode("utf-8")))
            if "guide_en.html" in names:
                _write_html(out / "guide_en.html", zf.read("guide_en.html").decode("utf-8"))
            if "meta.json" in names:
                (out / "meta.json").write_bytes(zf.read("meta.json"))
            for name in names:
                safe = _safe_zip_name(name)
                if not safe or not safe.startswith("assets/"):
                    continue
                dest = out / safe
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(zf.read(name))
    except PackError:
        raise
    except (OSError, UnicodeDecodeError, json.JSONDecodeError, zipfile.BadZipFile, ValueError) as exc:
        raise PackError(f"Corrupted guide package: {exc}") from exc
    return out
