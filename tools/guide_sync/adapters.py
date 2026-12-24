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
from htmltree import Node, parse_html, text_content
from pobcode import is_planner_url, planner_from_maxroll_post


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
    parsed["changelog_hash"] = changelog_hash(parsed.get("changelog") or [])
    parsed["plain"] = _plain_from_html(parsed["content_html"])
    parsed["text_length"] = len(parsed["plain"])
    return parsed


def parse_maxroll(html: str, origin: str = "") -> dict[str, Any]:
    parsed = parse_generic(html, origin)
    ctx = remix_context(html)
    post = _maxroll_post(ctx) if ctx else None
    if post:
        parsed["title"] = post.get("title") or parsed["title"]
        parsed["updated"] = post.get("modifiedIso") or parsed["updated"]
        changelog = _maxroll_changelog(post)
        if changelog:
            parsed["changelog"] = changelog
            parsed["what_changed"] = _summarize_changelog(changelog)
        planner = _maxroll_planner(post)
        if planner:
            parsed["planner_url"] = planner
            if is_planner_url(parsed.get("pob_url")):
                parsed["pob_url"] = None
        article = _extract_tag_html(html, "article") or parsed.get("content_html") or ""
        structured = maxroll_structured_html(post, article)
        if structured:
            parsed["content_html"] = structured
            parsed["plain"] = _plain_from_html(structured)
            parsed["text_length"] = len(parsed["plain"])
            parsed["_planner"] = planner_from_maxroll_post(post)
            return parsed
        parsed["_planner"] = planner_from_maxroll_post(post)
    article = _extract_tag_html(html, "article")
    if article:
        parsed["content_html"] = article
        parsed["plain"] = _plain_from_html(article)
        parsed["text_length"] = len(parsed["plain"])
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
    main = _extract_tag_html(html, "main") or _extract_tag_html(html, "article")
    if main:
        parsed["content_html"] = main
    return parsed


def parse_generic(html: str, origin: str = "") -> dict[str, Any]:
    content = (
        _extract_tag_html(html, "article")
        or _extract_tag_html(html, "main")
        or html
    )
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


def _extract_tag_html(html: str, tag: str) -> str | None:
    match = re.search(rf"<{tag}\b[^>]*>", html, re.I)
    if not match:
        return None
    start = match.start()
    lower = html.lower()
    open_tag = f"<{tag.lower()}"
    close_tag = f"</{tag.lower()}>"
    i = match.end()
    depth = 1
    while i < len(html) and depth:
        next_open = lower.find(open_tag, i)
        next_close = lower.find(close_tag, i)
        if next_close < 0:
            return html[start:]
        if next_open >= 0 and next_open < next_close:
            depth += 1
            i = next_open + len(open_tag)
        else:
            depth -= 1
            i = next_close + len(close_tag)
            if depth == 0:
                return html[start:i]
    return html[start:]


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
