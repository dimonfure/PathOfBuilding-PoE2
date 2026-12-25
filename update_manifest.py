"""This script requires Python 3.10.0 or higher to run."""

import configparser
import fnmatch
import hashlib
import logging
import pathlib
import re
import xml.etree.ElementTree as Et
from typing import Any, Callable

alphanumeric_pattern = re.compile(r"(\d+)")
# Upstream uses three-part semver (0.28.1). This fork also publishes four-part
# Russian rebuilds such as 0.28.1.1.
version_pattern = re.compile(r"^\d+\.\d+\.\d+(?:\.\d+)?$")


def _exclude_file(file_patterns: set[str], path: pathlib.Path) -> bool:
    """Whether to exclude a single file. Supports glob patterns (e.g., '*.scm').

    Patterns without a slash match the file name. Patterns with a slash match
    the path from the repository root, so `src/changelog.txt` can be excluded
    without dropping the real root `changelog.txt`.
    """
    posix = path.as_posix()
    name = path.name
    for pattern in file_patterns:
        if "/" in pattern or "\\" in pattern:
            if fnmatch.fnmatch(posix, pattern.replace("\\", "/")):
                return True
        elif fnmatch.fnmatch(name, pattern):
            return True
    return False


def _exclude_directory(directory_names: set[str], path: pathlib.Path) -> bool:
    """Whether a file sits under one of the configured directories or listed paths."""
    path_parts = path.parts
    for directory in directory_names:
        dir_parts = tuple(part for part in directory.replace("\\", "/").split("/") if part)
        if dir_parts and path_parts[: len(dir_parts)] == dir_parts:
            return True
    return False


def _parse_list_option(config: configparser.ConfigParser, section: str, option: str) -> set[str]:
    """Split a comma-separated option into a cleaned set of entries."""
    if not config.has_option(section, option):
        return set()
    return {
        entry
        for entry in map(str.strip, config[section][option].split(","))
        if entry
    }


def _alphanumeric(key: str) -> list[int | str]:
    """Natural sorting order for numbers, e.g. 10 follows 9."""
    return [
        int(character) if character.isdigit() else character.lower()
        for character in re.split(alphanumeric_pattern, key)
    ]


def create_manifest(version: str | None = None, replace: bool = False) -> None:
    """Generate new SHA1 hashes and version number for Path of Building's manifest file.

    :param version: Three- or four-part version number, e.g. 0.28.1 or 0.28.1.1.
    :param replace: Whether to overwrite the existing manifest file.
    :return:
    """
    base_path = pathlib.Path().absolute()
    try:
        old_manifest = Et.parse(base_path / "manifest.xml")
    except FileNotFoundError:
        logging.critical(f"Manifest file not found in path '{base_path}'")
        return
    old_root = old_manifest.getroot()
    if (old_version := old_root.find("Version")) is None:
        logging.critical(f"Manifest file in {base_path} has no element 'Version'")
        return
    if (new_version := version or old_version.get("number")) is None:
        logging.critical(f"Manifest file in {base_path} has no attribute 'number'")
        return
    if not version_pattern.fullmatch(new_version):
        logging.critical(
            f"Version '{new_version}' must be three- or four-part numeric, e.g. 0.28.1 or 0.28.1.1"
        )
        raise SystemExit(1)

    config = configparser.ConfigParser()
    try:
        config.read("manifest.cfg")
    except FileNotFoundError:
        logging.critical(f"Manifest configuration file not found in path '{base_path}'")
        return

    # Fork updates come from dimonfure/RuPathOfBuilding-PoE2. The program glob
    # includes src/L10n and Guides tab files (Classes/GuidesTab.lua,
    # Modules/GuideSync.lua, Data/Guides) unless they are listed in exclude-*.
    base_url = "https://raw.githubusercontent.com/dimonfure/RuPathOfBuilding-PoE2/{branch}/"
    parts: list[dict[str, str]] = []
    for part in config.sections():
        url = base_url + config[part]["path"]
        url_with_trailing_slash = url if url.endswith("/") else url + "/"
        attributes = (
            {"part": part, "platform": "win32", "url": url_with_trailing_slash}
            if part == "runtime"
            else {"part": part, "url": url_with_trailing_slash}
        )
        parts.append(attributes)

    files: list[dict[str, str]] = []
    for section in config.sections():
        include_files = _parse_list_option(config, section, "include-files")
        include_dirs = _parse_list_option(config, section, "include-directories")
        exclude_files = _parse_list_option(config, section, "exclude-files")
        exclude_dirs = _parse_list_option(config, section, "exclude-directories")
        source = pathlib.Path(config[section]["path"])
        for path in source.glob("**/*.*"):
            if include_files and not _exclude_file(include_files, path):
                continue
            if include_dirs and not _exclude_directory(include_dirs, path):
                continue
            if exclude_files and _exclude_file(exclude_files, path):
                continue
            if exclude_dirs and _exclude_directory(exclude_dirs, path):
                continue
            data = path.read_bytes()
            # Normalize line endings for non-binary files in case they were accidentally mixed
            if b"\0" not in data:
                data = re.sub(rb"\r\n?|\n", b"\r\n", data)
            sha1 = hashlib.sha1(data).hexdigest()
            name = path.relative_to(config[section]["path"]).as_posix()
            attributes = (
                {"name": name, "part": section, "runtime": "win32", "sha1": sha1}
                if path.suffix in [".dll", ".exe"]
                else {"name": name, "part": section, "sha1": sha1}
            )
            files.append(attributes)

    files.sort(key=lambda attr: (attr["part"], _alphanumeric(attr["name"])))

    required_program = {
        "Classes/GuidesTab.lua",
        "Modules/GuideSync.lua",
        "Modules/L10n.lua",
        "L10n/ru.lua",
        "L10n/ru_exact.tsv",
        "L10n/ru_stats.tsv",
        "L10n/glyphs.lua",
        "L10n/guide_translation_instructions.txt",
        "UpdateCheck.lua",
        "Launch.lua",
    }
    present = {item["name"] for item in files if item["part"] == "program"}
    missing = sorted(required_program - present)
    if missing:
        logging.critical("Manifest is missing required Russian/Guides files: " + ", ".join(missing))
        raise SystemExit(1)

    # The Russian fork updates from ru-mod. Branch and platform must be present or
    # Launch/UpdateCheck treat the file as an invalid local manifest.
    version_branch = "ru-mod"
    version_platform = "win32"

    root = Et.Element("PoBVersion")
    Et.SubElement(
        root,
        "Version",
        number=new_version,
        branch=version_branch,
        platform=version_platform,
    )
    for attributes in parts:
        Et.SubElement(root, "Source", attributes)
    for attributes in files:
        Et.SubElement(root, "File", attributes)
    file_name = "manifest.xml" if replace else "manifest-updated.xml"
    tree = Et.ElementTree(root)
    Et.indent(tree, "\t")
    tree.write(base_path / file_name, encoding="UTF-8", xml_declaration=True)
    if version is not None:
        logging.info(f"Updated to version {version}")


def cli() -> None:
    """CLI for conveniently updating Path of Building's manifest file."""
    import argparse

    parser = argparse.ArgumentParser(
        usage="%(prog)s [options]",
        description="Update Path of Building's manifest file for a new release.",
        allow_abbrev=False,
    )
    parser.add_argument("--version", action="version", version="2.0.0")
    logging_level = parser.add_mutually_exclusive_group()
    logging_level.add_argument(
        "-v", "--verbose", action="store_true", help="Print more logging information"
    )
    logging_level.add_argument(
        "-q", "--quiet", action="store_true", help="Print no logging information"
    )
    parser.add_argument("--in-place", action="store_true", help="Replace original file")
    parser.add_argument(
        "--set-version",
        action="store",
        help="Set manifest version number",
        metavar="SEMVER",
    )
    args = parser.parse_args()
    if args.verbose:
        logging.basicConfig(level=logging.INFO)
    elif args.quiet:
        logging.basicConfig(level=logging.CRITICAL + 1)
    create_manifest(args.set_version or None, args.in_place)


if __name__ == "__main__":
    cli()
