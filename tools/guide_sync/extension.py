"""Build the unpacked browser extension that overlays pre-translated text on live guides."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any

from dictionary import Dictionary
from glossary import Glossary
from instructions import instructions_path, load_instructions
from overlay import load_translations, overlay_entries
from paths import extension_template_dir, guide_dir, l10n_exact, l10n_stats

GLOSSARY_FORMAT = "1"
GLOSSARY_JS = "glossary_data.js"
TRANSLATIONS_JS = "translations_data.js"
TRANSLATIONS_JSON = "translations_data.json"
GLOSSARY_STAMP = "glossary_data.stamp"


def _js_assign(name: str, payload: Any) -> str:
    data = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return f"globalThis.{name} = {data};\n"


def _write_if_changed(path: Path, data: bytes) -> bool:
    if path.is_file() and path.read_bytes() == data:
        return False
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)
    return True


def _glossary_stamp(root: Path) -> str:
    digest = hashlib.sha1(GLOSSARY_FORMAT.encode())
    for path in (l10n_exact(root), l10n_stats(root), instructions_path(root)):
        try:
            stat = path.stat()
            digest.update(f"{path.name}:{stat.st_size}:{stat.st_mtime_ns};".encode())
        except OSError:
            digest.update(f"{path.name}:missing;".encode())
    return digest.hexdigest()


def build_glossary(root: Path) -> Glossary:
    instructions = load_instructions(root)
    dictionary = Dictionary(l10n_exact(root), l10n_stats(root), instructions.terms)
    return Glossary.from_dictionary(dictionary)


def write_glossary(root: Path, ext_dir: Path) -> dict[str, Any]:
    """glossary_data.js from ru_exact.tsv, ru_stats.tsv and [TERMS]; rebuilt only when they change."""
    target = ext_dir / GLOSSARY_JS
    stamp_file = ext_dir / GLOSSARY_STAMP
    stamp = _glossary_stamp(root)
    if target.is_file() and stamp_file.is_file() and stamp_file.read_text(encoding="utf-8").strip() == stamp:
        return {"rebuilt": False}
    glossary = build_glossary(root)
    _write_if_changed(target, _js_assign("__POB_RU_GLOSSARY", glossary.payload()).encode("utf-8"))
    stamp_file.write_text(stamp + "\n", encoding="utf-8")
    return {"rebuilt": True, "exact": len(glossary.exact), "stats": len(glossary.stats)}


def collect_translations(root: Path, guides: list[dict[str, Any]], first_id: str | None = None) -> dict[str, Any]:
    """Merge every guide's translations.json; the opened guide wins on identical English text."""
    ordered = [g for g in guides if g.get("id") != first_id]
    ordered += [g for g in guides if g.get("id") == first_id]
    merged: dict[str, Any] = {}
    for guide in ordered:
        guide_id = guide.get("id")
        if not guide_id:
            continue
        for key, value in overlay_entries(load_translations(guide_dir(root, str(guide_id)))):
            merged[key] = value
    return merged


def build_extension(
    root: Path,
    ext_dir: Path,
    guides: list[dict[str, Any]],
    *,
    open_id: str | None = None,
    mode: str = "ru",
) -> dict[str, Any]:
    template = extension_template_dir(root)
    ext_dir.mkdir(parents=True, exist_ok=True)
    for src in template.iterdir():
        if src.is_file():
            _write_if_changed(ext_dir / src.name, src.read_bytes())
    glossary = write_glossary(root, ext_dir)
    entries = collect_translations(root, guides, open_id)
    stamp = hashlib.sha1(json.dumps(entries, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()
    payload = {
        "version": 1,
        "stamp": stamp,
        "launch": f"{time.time_ns():x}",
        "defaultMode": "en" if mode == "en" else "ru",
        "guide": open_id,
        "entries": entries,
    }
    _write_if_changed(ext_dir / TRANSLATIONS_JS, _js_assign("__POB_RU_TRANSLATIONS", payload).encode("utf-8"))
    _write_if_changed(
        ext_dir / TRANSLATIONS_JSON,
        json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"),
    )
    return {"dir": str(ext_dir), "entries": len(entries), "glossary": glossary, "mode": payload["defaultMode"]}
