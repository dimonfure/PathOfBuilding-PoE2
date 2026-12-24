"""Export and import a translated guide as .zip or .json."""

from __future__ import annotations

import json
import zipfile
from pathlib import Path

from paths import guide_dir
from store import load_json


def export_guide(root: Path, guide_id: str, dest: Path) -> Path:
    src = guide_dir(root, guide_id)
    if not (src / "guide.html").is_file():
        raise FileNotFoundError(f"No translated guide for {guide_id}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.suffix.lower() == ".json":
        payload = {
            "id": guide_id,
            "meta": load_json(src / "meta.json", {}),
            "guide_html": (src / "guide.html").read_text(encoding="utf-8"),
        }
        dest.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return dest
    with zipfile.ZipFile(dest, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.write(src / "guide.html", "guide.html")
        if (src / "meta.json").is_file():
            zf.write(src / "meta.json", "meta.json")
    return dest


def import_guide(root: Path, guide_id: str, src: Path) -> Path:
    out = guide_dir(root, guide_id)
    out.mkdir(parents=True, exist_ok=True)
    if src.suffix.lower() == ".json":
        payload = json.loads(src.read_text(encoding="utf-8"))
        (out / "guide.html").write_text(payload.get("guide_html") or "", encoding="utf-8")
        meta = payload.get("meta") or {}
        (out / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return out
    with zipfile.ZipFile(src, "r") as zf:
        zf.extract("guide.html", out)
        if "meta.json" in zf.namelist():
            zf.extract("meta.json", out)
    return out
