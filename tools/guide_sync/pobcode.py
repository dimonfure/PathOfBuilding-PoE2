"""Convert Maxroll PoE 2 planner JSON into a native PoB 2 build code."""

from __future__ import annotations

import base64
import json
import re
import zlib
from pathlib import Path
from typing import Any
from urllib.request import Request, urlopen
from xml.sax.saxutils import escape

PLANNER_RE = re.compile(r"https?://(?:www\.)?maxroll\.gg/poe2/planner/([A-Za-z0-9_-]+)", re.I)
PLANNER_API = "https://planners.maxroll.gg/profiles/poe2/{id}"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

# Fallback when TreeData is unavailable: integerId is also PoB classId after LoadTree.
CLASS_FALLBACK = {
    "Ranger1": (2, 1, "Ranger", "Deadeye", "Ranger1"),
    "Ranger3": (2, 2, "Ranger", "Pathfinder", "Ranger3"),
    "Huntress1": (8, 1, "Huntress", "Amazon", "Huntress1"),
    "Huntress2": (8, 2, "Huntress", "Spirit Walker", "Huntress2"),
    "Huntress3": (8, 3, "Huntress", "Ritualist", "Huntress3"),
    "Warrior1": (6, 1, "Warrior", "Titan", "Warrior1"),
    "Warrior2": (6, 2, "Warrior", "Warbringer", "Warrior2"),
    "Warrior3": (6, 3, "Warrior", "Smith of Kitava", "Warrior3"),
    "Witch1": (1, 1, "Witch", "Infernalist", "Witch1"),
    "Witch2": (1, 2, "Witch", "Blood Mage", "Witch2"),
    "Witch3": (1, 3, "Witch", "Lich", "Witch3"),
    "Witch3b": (1, 4, "Witch", "Abyssal Lich", "Witch3b"),
    "Sorceress1": (7, 1, "Sorceress", "Stormweaver", "Sorceress1"),
    "Sorceress2": (7, 2, "Sorceress", "Chronomancer", "Sorceress2"),
    "Sorceress3": (7, 3, "Sorceress", "Disciple of Varashta", "Sorceress3"),
    "Mercenary1": (9, 1, "Mercenary", "Tactician", "Mercenary1"),
    "Mercenary2": (9, 2, "Mercenary", "Witchhunter", "Mercenary2"),
    "Mercenary3": (9, 3, "Mercenary", "Gemling Legionnaire", "Mercenary3"),
    "Monk1": (10, 1, "Monk", "Martial Artist", "Monk1"),
    "Monk2": (10, 2, "Monk", "Invoker", "Monk2"),
    "Monk3": (10, 3, "Monk", "Acolyte of Chayula", "Monk3"),
    "Druid1": (11, 1, "Druid", "Oracle", "Druid1"),
    "Druid2": (11, 2, "Druid", "Shaman", "Druid2"),
}

BASE_CLASS = {
    "Ranger": (2, "Ranger"),
    "Huntress": (8, "Huntress"),
    "Warrior": (6, "Warrior"),
    "Witch": (1, "Witch"),
    "Sorceress": (7, "Sorceress"),
    "Mercenary": (9, "Mercenary"),
    "Monk": (10, "Monk"),
    "Druid": (11, "Druid"),
    "Shadow": (4, "Shadow"),
    "Duelist": (3, "Duelist"),
    "DexFour": (2, "Ranger"),
    "DexFourb": (8, "Huntress"),
    "StrFour": (6, "Warrior"),
    "IntFour": (1, "Witch"),
    "IntFourb": (7, "Sorceress"),
    "StrDexFour": (9, "Mercenary"),
    "DexIntFour": (10, "Monk"),
    "StrIntFour": (11, "Druid"),
}


def planner_id_from_url(url: str | None) -> str | None:
    if not url:
        return None
    match = PLANNER_RE.search(url)
    return match.group(1) if match else None


def is_planner_url(url: str | None) -> bool:
    return bool(planner_id_from_url(url or ""))


def encode_pob_code(xml_text: str) -> str:
    compressed = zlib.compress(xml_text.encode("utf-8"))
    return base64.urlsafe_b64encode(compressed).decode("ascii")


def decode_pob_code(code: str) -> str:
    padded = code + "=" * ((4 - len(code) % 4) % 4)
    raw = base64.urlsafe_b64decode(padded.encode("ascii"))
    return zlib.decompress(raw).decode("utf-8")


def fetch_planner(planner_id: str, timeout: int = 30) -> dict[str, Any]:
    url = PLANNER_API.format(id=planner_id)
    req = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urlopen(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8"))
    data = payload.get("data")
    if isinstance(data, str):
        payload["data"] = json.loads(data)
    return payload


def planner_from_maxroll_post(post: dict[str, Any] | None) -> dict[str, Any] | None:
    if not isinstance(post, dict):
        return None
    for block in post.get("gutenbergBlock") or []:
        profile = (block or {}).get("plannerProfile") if isinstance(block, dict) else None
        if isinstance(profile, dict) and profile.get("data"):
            data = profile["data"]
            if isinstance(data, str):
                try:
                    data = json.loads(data)
                except json.JSONDecodeError:
                    continue
            return {
                "id": profile.get("id"),
                "name": profile.get("name"),
                "class": profile.get("class"),
                "data": data,
            }
    return None


def convert_planner(
    planner: dict[str, Any],
    *,
    tree_json: Path | None = None,
) -> str | None:
    data = planner.get("data") if isinstance(planner.get("data"), dict) else planner
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except json.JSONDecodeError:
            return None
    if not isinstance(data, dict):
        return None
    profiles = [item for item in (data.get("profiles") or []) if isinstance(item, dict)]
    if not profiles:
        return None
    class_map = _load_class_map(tree_json)
    specs: list[str] = []
    build_class = "Huntress"
    build_ascend = "None"
    level = 1
    for profile in profiles:
        class_id, ascend_id, class_name, ascend_name, ascend_internal = _resolve_class(
            profile.get("ascendancy") or planner.get("class") or profile.get("class"),
            profile.get("class"),
            class_map,
        )
        if not class_id:
            continue
        build_class = class_name
        build_ascend = ascend_name or "None"
        level = max(level, int(profile.get("level") or 1))
        passives = profile.get("passives") or {}
        variants = passives.get("variants") if isinstance(passives, dict) else None
        if not isinstance(variants, list) or not variants:
            continue
        for v_idx, variant in enumerate(variants):
            if not isinstance(variant, dict):
                continue
            nodes = [str(n) for n in (variant.get("history") or variant.get("nodes") or []) if str(n).isdigit() or isinstance(n, int)]
            if not nodes:
                continue
            title = str(profile.get("name") or variant.get("name") or f"Spec {len(specs)+1}")
            variant_name = str(variant.get("name") or "")
            if len(variants) > 1 and variant_name and variant_name != title:
                title = f"{title} / {variant_name}"
            elif len(variants) > 1:
                title = f"{title} ({v_idx + 1})"
            overrides = _attribute_overrides(variant.get("attributes") or {})
            spec = (
                f'<Spec title="{escape(title)}" treeVersion="1_0" '
                f'classId="{class_id}" ascendClassId="{ascend_id}" '
                f'classInternalId="{class_id}" ascendancyInternalId="{escape(ascend_internal)}" '
                f'secondaryAscendClassId="0" nodes="{",".join(nodes)}" masteryEffects="">'
                f"{overrides}</Spec>"
            )
            specs.append(spec)
    if not specs:
        return None
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<PathOfBuilding2>"
        f'<Build level="{level}" className="{escape(build_class)}" ascendClassName="{escape(build_ascend)}" '
        'mainSocketGroup="1" viewMode="TREE" characterLevelAutoMode="false"/>'
        f'<Tree activeSpec="1">{"".join(specs)}</Tree>'
        "</PathOfBuilding2>"
    )
    return encode_pob_code(xml)


def convert_planner_url(url: str, *, cached: dict[str, Any] | None = None, tree_json: Path | None = None) -> str | None:
    planner_id = planner_id_from_url(url)
    if not planner_id:
        return None
    planner = cached
    if planner is None:
        try:
            planner = fetch_planner(planner_id)
        except Exception:
            return None
    return convert_planner(planner, tree_json=tree_json)


def _attribute_overrides(attributes: dict[str, Any]) -> str:
    buckets = {"str": [], "dex": [], "int": []}
    names = {0: "str", 1: "dex", 2: "int", "0": "str", "1": "dex", "2": "int",
             "str": "str", "dex": "dex", "int": "int",
             "strength": "str", "dexterity": "dex", "intelligence": "int"}
    for node_id, value in attributes.items():
        key = names.get(value if not isinstance(value, str) else value.lower(), None)
        if key is None and isinstance(value, dict):
            key = names.get(str(value.get("id") or value.get("name") or "").lower())
        if key:
            buckets[key].append(str(node_id))
    if not any(buckets.values()):
        return ""
    return (
        "<Overrides><AttributeOverride "
        f'strNodes="{",".join(buckets["str"])}" '
        f'dexNodes="{",".join(buckets["dex"])}" '
        f'intNodes="{",".join(buckets["int"])}"/></Overrides>'
    )


def _resolve_class(
    ascendancy: Any,
    class_name: Any,
    class_map: dict[str, tuple[int, int, str, str, str]],
) -> tuple[int, int, str, str, str]:
    for key in (ascendancy, class_name):
        token = str(key or "")
        if token in class_map:
            return class_map[token]
        if token in CLASS_FALLBACK:
            return CLASS_FALLBACK[token]
        if token in BASE_CLASS:
            class_id, name = BASE_CLASS[token]
            return class_id, 0, name, "None", ""
    return 0, 0, "", "", ""


def _load_class_map(tree_json: Path | None) -> dict[str, tuple[int, int, str, str, str]]:
    mapping = dict(CLASS_FALLBACK)
    if not tree_json or not tree_json.is_file():
        return mapping
    try:
        data = json.loads(tree_json.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return mapping
    for cls in data.get("classes") or []:
        if not isinstance(cls, dict):
            continue
        class_id = int(cls.get("integerId") or 0)
        class_name = str(cls.get("name") or "")
        if class_name:
            mapping[class_name] = (class_id, 0, class_name, "None", "")
        for idx, ascend in enumerate(cls.get("ascendancies") or [], start=1):
            if not isinstance(ascend, dict):
                continue
            internal = str(ascend.get("internalId") or "")
            ascend_name = str(ascend.get("name") or ascend.get("id") or "")
            entry = (class_id, idx, class_name, ascend_name, internal)
            if internal:
                mapping[internal] = entry
            if ascend_name:
                mapping[ascend_name] = entry
    return mapping
