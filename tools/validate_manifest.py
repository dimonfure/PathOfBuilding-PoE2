"""Validate manifest.xml against UpdateCheck.lua hash rules and fork update URLs."""

from __future__ import annotations

import hashlib
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PART_DIRS = {
    "default": ROOT,
    "runtime": ROOT / "runtime",
    "program": ROOT / "src",
    "tree": ROOT / "src",
}
REQUIRED = {
    "L10n/ru.lua",
    "L10n/ru_exact.tsv",
    "L10n/ru_stats.tsv",
    "L10n/glyphs.lua",
    "L10n/guide_translation_instructions.txt",
    "Classes/GuidesTab.lua",
    "Modules/GuideSync.lua",
    "Modules/L10n.lua",
    "UpdateCheck.lua",
    "Launch.lua",
}
FORK = "dimonfure/RuPathOfBuilding-PoE2"
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(?:\.\d+)?$")


def file_hashes(path: Path) -> tuple[str, str, str]:
    data = path.read_bytes()
    raw = hashlib.sha1(data).hexdigest()
    lf_to_crlf = hashlib.sha1(data.replace(b"\n", b"\r\n")).hexdigest()
    generated = data
    if b"\0" not in data:
        generated = re.sub(rb"\r\n?|\n", b"\r\n", data)
    gen = hashlib.sha1(generated).hexdigest()
    return raw, lf_to_crlf, gen


def main() -> int:
    manifest_path = ROOT / "manifest.xml"
    tree = ET.parse(manifest_path)
    root = tree.getroot()
    version = root.find("Version")
    errors: list[str] = []
    if version is None:
        errors.append("missing Version element")
    else:
        if version.get("branch") != "ru-mod":
            errors.append(f"branch is {version.get('branch')!r}, expected ru-mod")
        if version.get("platform") != "win32":
            errors.append(f"platform is {version.get('platform')!r}, expected win32")
        number = version.get("number") or ""
        if not number:
            errors.append("Version has no number")
        elif not VERSION_RE.fullmatch(number):
            errors.append(
                f"Version number {number!r} must be three- or four-part numeric, e.g. 0.28.1 or 0.28.1.1"
            )

    sources = list(root.findall("Source"))
    if not sources:
        errors.append("no Source elements")
    for source in sources:
        url = source.get("url") or ""
        if FORK not in url:
            errors.append(f"Source {source.get('part')} is not the dimonfure fork: {url}")
        if "{branch}" not in url:
            errors.append(f"Source {source.get('part')} is missing {{branch}}")

    names = set()
    missing_files = 0
    hash_mismatch = 0
    for node in root.findall("File"):
        raw_name = node.get("name") or ""
        name = raw_name.replace("{space}", " ")
        part = node.get("part") or "program"
        names.add(raw_name)
        if name.startswith("Update/") or (name == "changelog.txt" and part == "program"):
            errors.append(f"updater temp path is in the manifest: {part}:{name}")
        base = PART_DIRS.get(part)
        if base is None:
            errors.append(f"unknown part {part} for {name}")
            continue
        path = base / name
        if not path.is_file():
            path = base / raw_name
        if not path.is_file():
            errors.append(f"missing file {(base / raw_name).relative_to(ROOT)}")
            missing_files += 1
            continue
        expected = (node.get("sha1") or "").lower()
        raw, crlf, gen = file_hashes(path)
        if expected not in {raw, crlf, gen}:
            errors.append(f"SHA1 mismatch {path.relative_to(ROOT)}: manifest {expected}")
            hash_mismatch += 1

    missing_required = sorted(REQUIRED - names)
    for name in missing_required:
        errors.append(f"required Guides/L10n file missing from manifest: {name}")

    print(f"files={len(names)} missing={missing_files} hash_mismatch={hash_mismatch}")
    if errors:
        for item in errors:
            print(item, file=sys.stderr)
        return 1
    print("manifest.xml is valid for the ru-mod updater")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
