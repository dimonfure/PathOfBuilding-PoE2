"""Site adapters: Maxroll, Mobalytics and a generic fallback."""

from __future__ import annotations

import re
from html import unescape
from typing import Any

from detect import (
    changelog_hash,
    extract_pob,
    extract_title,
    extract_updated,
    next_data,
    remix_context,
)
from htmlguide import maxroll_structured_html, sanitize_html
from htmltree import Node, find_all, find_first, parse_html, serialize, text_content
from pobcode import PLANNER_RE, is_planner_url, planner_from_maxroll_post

MIN_READABLE_CHARS = 80
CHROME_TAGS = {"nav", "footer"}
BODY_CHROME_TAGS = {"nav", "footer", "header", "aside"}
SECTION_TAGS = ("h1", "h2", "h3", "h4", "p", "li", "table")
PLANNER_SKIP_IDS = {
    "community-builds",
    "community-strategies",
    "maxroll-builds",
    "maxroll-strategies",
}
CHANGELOG_DATE_RE = re.compile(
    r"^(?:(?:\d{4}-\d{2}-\d{2})|(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},\s+\d{4})$",
    re.I,
)
PROFILE_ATTR_RE = re.compile(r'data-poe2-profile=["\']([A-Za-z0-9_-]+)["\']', re.I)
REL_PLANNER_RE = re.compile(r"/poe2/planner/([A-Za-z0-9_-]+)", re.I)


def parse_guide(html: str, site: str, origin: str = "") -> dict[str, Any]:
    if site == "maxroll":
        parsed = parse_maxroll(html, origin)
    elif site == "mobalytics":
        parsed = parse_mobalytics(html, origin)
    else:
        parsed = parse_generic(html, origin)
    parsed["site"] = site
    parsed["origin"] = origin
    if is_planner_url(parsed.get("pob_url")):
        parsed["planner_url"] = parsed.get("planner_url") or parsed.get("pob_url")
        parsed["pob_url"] = None
    parsed["content_html"] = sanitize_html(parsed.get("content_html") or "")
    parsed["plain"] = _plain_from_html(parsed["content_html"])
    if len(parsed["plain"]) < MIN_READABLE_CHARS:
        fallback = sanitize_html(extract_readable_html(html))
        fallback_plain = _plain_from_html(fallback)
        if len(fallback_plain) > len(parsed["plain"]):
            parsed["content_html"] = fallback
            parsed["plain"] = fallback_plain
    parsed["changelog_hash"] = changelog_hash(parsed.get("changelog") or [])
    parsed["text_length"] = len(parsed["plain"])
    return parsed


def parse_maxroll(html: str, origin: str = "") -> dict[str, Any]:
    parsed = parse_generic(html, origin)
    html_content = extract_readable_html(html)
    if html_content:
        parsed["content_html"] = html_content
        parsed["plain"] = _plain_from_html(html_content)
        parsed["text_length"] = len(parsed["plain"])
        changelog = extract_changelog_from_html(html_content)
        if changelog:
            parsed["changelog"] = changelog
            parsed["what_changed"] = _summarize_changelog(changelog)
    planner = planner_from_maxroll_html(html_content or html)
    if planner:
        parsed["planner_url"] = planner
        if is_planner_url(parsed.get("pob_url")):
            parsed["pob_url"] = None
    ctx = remix_context(html)
    post = _maxroll_post(ctx) if ctx else None
    if post:
        parsed["title"] = post.get("title") or parsed["title"]
        parsed["updated"] = post.get("modifiedIso") or parsed["updated"]
        changelog = _maxroll_changelog(post)
        if changelog:
            parsed["changelog"] = changelog
            parsed["what_changed"] = _summarize_changelog(changelog)
        post_planner = _maxroll_planner(post)
        if post_planner:
            parsed["planner_url"] = post_planner
            if is_planner_url(parsed.get("pob_url")):
                parsed["pob_url"] = None
        structured = maxroll_structured_html(post, html_content)
        if structured and len(_plain_from_html(structured)) >= MIN_READABLE_CHARS:
            parsed["content_html"] = structured
            parsed["plain"] = _plain_from_html(structured)
            parsed["text_length"] = len(parsed["plain"])
        parsed["_planner"] = planner_from_maxroll_post(post)
    return parsed


def parse_mobalytics(html: str, origin: str = "") -> dict[str, Any]:
    parsed = parse_generic(html, origin)
    data = next_data(html)
    if data:
        title = _find_key(data, ("title", "name", "buildName"))
        if isinstance(title, str) and title.strip():
            parsed["title"] = title.strip()
        updated = _find_key(data, ("updatedAt", "updated_at", "lastUpdated", "dateModified", "modifiedAt"))
        if isinstance(updated, str) and updated:
            parsed["updated"] = updated[:10]
        changelog = _mobalytics_changelog(data)
        if changelog:
            parsed["changelog"] = changelog
            parsed["what_changed"] = _summarize_changelog(changelog)
        pob = _find_pob_in_obj(data)
        if pob.get("pob_url"):
            parsed["pob_url"] = pob["pob_url"]
        if pob.get("pob_code"):
            parsed["pob_code"] = pob["pob_code"]
    readable = extract_readable_html(html)
    if readable:
        parsed["content_html"] = readable
    return parsed


def parse_generic(html: str, origin: str = "") -> dict[str, Any]:
    content = extract_readable_html(html)
    pob = extract_pob(html)
    changelog = extract_changelog_from_html(content)
    return {
        "title": extract_title(html) or "Untitled guide",
        "updated": extract_updated(html),
        "changelog": changelog,
        "pob_url": pob["pob_url"],
        "pob_code": pob["pob_code"],
        "planner_url": None,
        "content_html": content,
        "what_changed": _summarize_changelog(changelog),
    }


def extract_changelog_from_html(html: str) -> list[dict[str, str]]:
    tree = parse_html(html)
    structured = _changelog_from_dated_items(tree)
    if structured:
        return structured
    heading = None
    for node in _iter_nodes(tree):
        if node.tag in {"h1", "h2", "h3", "h4"} and "changelog" in text_content(node).lower():
            heading = node
            break
    if heading is None:
        match = re.search(
            r"(?:changelog|patch notes|what.?s new)(.*)$",
            html,
            re.I | re.S,
        )
        if not match:
            return []
        text = unescape(re.sub(r"<[^>]+>", "\n", match.group(1)))
        return _lines_to_changelog(text)
    collecting = False
    chunks: list[str] = []
    for node in _iter_nodes(tree):
        if node is heading:
            collecting = True
            continue
        if collecting and node.tag in {"h1", "h2", "h3"} and node is not heading:
            break
        if collecting and node.tag in {"p", "li", "h4", "time"}:
            value = text_content(node).strip()
            if value:
                chunks.append(value)
    return _lines_to_changelog("\n".join(chunks))


def _changelog_from_dated_items(tree: Node) -> list[dict[str, str]]:
    heading = None
    for node in _iter_nodes(tree):
        if node.tag in {"h1", "h2", "h3", "h4"} and "changelog" in text_content(node).lower():
            heading = node
            break
    if heading is None:
        return []
    entries: list[dict[str, str]] = []
    collecting = False
    for node in _iter_nodes(tree):
        if node is heading:
            collecting = True
            continue
        if not collecting:
            continue
        if node.tag in {"h1", "h2"} and node is not heading:
            break
        if node.tag != "li":
            continue
        date = ""
        for child in node.children:
            if child.tag in {"h3", "h4", "time", "button"}:
                candidate = re.sub(r"\s+", " ", text_content(child)).strip()
                if CHANGELOG_DATE_RE.match(candidate):
                    date = candidate
                    break
        if not date:
            continue
        texts: list[str] = []
        for child in _iter_nodes(node):
            if child.tag in {"p", "li"} and child is not node:
                value = re.sub(r"\s+", " ", text_content(child)).strip()
                if value:
                    texts.append(value)
        text = " ".join(texts).strip()
        if not text:
            remainder = re.sub(r"\s+", " ", text_content(node)).strip()
            if remainder.lower().startswith(date.lower()):
                remainder = remainder[len(date) :].strip()
            text = remainder
        if text:
            entries.append({"date": date, "text": text})
        if len(entries) >= 30:
            break
    return entries


def _lines_to_changelog(text: str) -> list[dict[str, str]]:
    entries: list[dict[str, str]] = []
    current_date = ""
    for raw in text.splitlines():
        line = re.sub(r"\s+", " ", raw).strip(" -*\t")
        if not line:
            continue
        date_match = re.match(
            r"^((?:\d{4}-\d{2}-\d{2})|(?:January|February|March|April|May|June|July|August|September|October|November|December)\s+\d{1,2},\s+\d{4})$",
            line,
            re.I,
        )
        if date_match:
            current_date = date_match.group(1)
            continue
        entries.append({"date": current_date, "text": line})
        if len(entries) >= 30:
            break
    return entries


def _summarize_changelog(entries: list[dict[str, str]]) -> str:
    if not entries:
        return ""
    first = entries[0]
    prefix = f"{first['date']}: " if first.get("date") else ""
    return (prefix + first.get("text", "")).strip()


def _plain_from_html(html: str) -> str:
    text = re.sub(r"(?is)<(script|style).*?>.*?</\1>", " ", html)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", unescape(text)).strip()


def _plain_len_node(node: Node) -> int:
    return len(re.sub(r"\s+", " ", text_content(node)).strip())


def _drop_chrome(node: Node, tags: set[str] | None = None) -> None:
    drop = tags if tags is not None else CHROME_TAGS
    kept: list[Node] = []
    for child in node.children:
        if child.tag in drop:
            continue
        _drop_chrome(child, drop)
        kept.append(child)
    node.children = kept


def _first_readable(nodes: list[Node]) -> Node | None:
    for node in nodes:
        if node is not None and _plain_len_node(node) >= MIN_READABLE_CHARS:
            return node
    return None


def _collect_sections(tree: Node) -> str:
    parts: list[str] = []
    skip_nested = {"table", "li"}
    for node in _iter_nodes(tree):
        if node.tag not in SECTION_TAGS:
            continue
        if node.tag in {"p", "li"} and _has_ancestor_tag(tree, node, skip_nested):
            continue
        chunk = serialize(node).strip()
        if chunk and _plain_from_html(chunk):
            parts.append(chunk)
    if not parts:
        return ""
    return "<article>" + "".join(parts) + "</article>"


def _has_ancestor_tag(root: Node, target: Node, tags: set[str]) -> bool:
    def walk_parent(node: Node, ancestors: list[str]) -> bool | None:
        if node is target:
            return any(tag in tags for tag in ancestors)
        for child in node.children:
            found = walk_parent(child, ancestors + [node.tag])
            if found is not None:
                return found
        return None

    return bool(walk_parent(root, []))


def extract_readable_html(html: str) -> str:
    """Take the guide body from article/main/page HTML, without nav or footer."""
    if not html:
        return ""
    tree = parse_html(html)
    _drop_chrome(tree)
    for tag in ("article", "main"):
        readable = _first_readable(find_all(tree, tag))
        if readable is not None:
            return serialize(readable)
    collected = _collect_sections(tree)
    if collected and len(_plain_from_html(collected)) >= MIN_READABLE_CHARS:
        return collected
    body = find_first(tree, "body")
    if body is not None:
        _drop_chrome(body, BODY_CHROME_TAGS)
        if _plain_len_node(body) >= MIN_READABLE_CHARS:
            return serialize(body)
    return collected


def _usable_planner_id(planner_id: str | None) -> str | None:
    if not planner_id:
        return None
    cleaned = planner_id.strip()
    if not cleaned or cleaned.lower() in PLANNER_SKIP_IDS:
        return None
    return cleaned


def planner_from_maxroll_html(html: str) -> str | None:
    if not html:
        return None
    profile = PROFILE_ATTR_RE.search(html)
    planner_id = _usable_planner_id(profile.group(1) if profile else None)
    if planner_id:
        return f"https://maxroll.gg/poe2/planner/{planner_id}"
    for match in PLANNER_RE.finditer(html):
        planner_id = _usable_planner_id(match.group(1))
        if planner_id:
            return f"https://maxroll.gg/poe2/planner/{planner_id}"
    for match in REL_PLANNER_RE.finditer(html):
        planner_id = _usable_planner_id(match.group(1))
        if planner_id:
            return f"https://maxroll.gg/poe2/planner/{planner_id}"
    return None


def _iter_nodes(node: Node):
    yield node
    for child in node.children:
        yield from _iter_nodes(child)


def _maxroll_post(ctx: dict[str, Any]) -> dict[str, Any] | None:
    try:
        post = ctx["state"]["loaderData"]["branch-posts"]["post"]
    except (KeyError, TypeError):
        return None
    return post if isinstance(post, dict) else None


def _lexical_text(node: Any) -> str:
    if isinstance(node, dict):
        if node.get("type") == "text" and isinstance(node.get("text"), str):
            return node["text"]
        if node.get("type") == "embed" and isinstance(node.get("text"), str):
            return node["text"]
        parts = [_lexical_text(child) for child in node.get("children") or []]
        if "root" in node:
            parts.append(_lexical_text(node["root"]))
        return "".join(parts)
    if isinstance(node, list):
        return "".join(_lexical_text(item) for item in node)
    return ""


def _maxroll_changelog(post: dict[str, Any]) -> list[dict[str, str]]:
    entries: list[dict[str, str]] = []
    blocks = post.get("gutenbergBlock") or []
    for block in blocks:
        profile = (block or {}).get("plannerProfile") or {}
        notes = ((profile.get("data") or {}).get("noteLists") or {}).get("changelog") or []
        for item in notes:
            text = _lexical_text(item.get("text")).strip()
            if not text:
                continue
            entries.append({"date": str(item.get("title") or ""), "text": text})
    return entries


def _maxroll_planner(post: dict[str, Any]) -> str | None:
    blocks = post.get("gutenbergBlock") or []
    for block in blocks:
        profile = (block or {}).get("plannerProfile") or {}
        planner_id = profile.get("id")
        if planner_id:
            return f"https://maxroll.gg/poe2/planner/{planner_id}"
    return None


def _find_key(obj: Any, keys: tuple[str, ...]) -> Any:
    if isinstance(obj, dict):
        for key in keys:
            if key in obj and obj[key] not in (None, ""):
                return obj[key]
        for value in obj.values():
            found = _find_key(value, keys)
            if found not in (None, ""):
                return found
    elif isinstance(obj, list):
        for item in obj[:50]:
            found = _find_key(item, keys)
            if found not in (None, ""):
                return found
    return None


def _mobalytics_changelog(data: dict[str, Any]) -> list[dict[str, str]]:
    raw = _find_key(data, ("changelog", "changeLog", "patchNotes", "updates"))
    entries: list[dict[str, str]] = []
    if isinstance(raw, str):
        return _lines_to_changelog(raw)
    if isinstance(raw, list):
        for item in raw[:30]:
            if isinstance(item, str):
                entries.append({"date": "", "text": item})
            elif isinstance(item, dict):
                date = str(item.get("date") or item.get("updatedAt") or item.get("title") or "")[:10]
                text = str(item.get("text") or item.get("description") or item.get("body") or "")
                if text:
                    entries.append({"date": date, "text": text})
    return entries


def _find_pob_in_obj(obj: Any) -> dict[str, str | None]:
    blob = str(obj)
    return extract_pob(blob)
