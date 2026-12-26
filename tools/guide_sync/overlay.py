"""Pre-translation of live web guides into an en -> ru map for the browser overlay.

Text is taken from the downloaded page HTML and from the embedded app state
(Maxroll `window.__remixContext`, Next.js `__NEXT_DATA__`) so build variant tabs,
FAQ answers and rotation notes that are not rendered yet are translated too.

Inline elements with text (links, skill/item chips, bold) become ⟦n⟧…⟦/n⟧ markers.
Attribute-less <span> wrappers are plain text runs (Maxroll renders every run that
way) and stay unmarked. The content script puts translated text back into the
same text nodes without moving React-owned DOM nodes.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Callable, Iterable

from blocks import block_hash
from cache import TranslationCache
from detect import next_data, remix_context
from dictionary import Dictionary
from glossary import Glossary, collapse, norm_key
from htmltree import BLOCK, Node, parse_html, text_content
from store import load_json, save_json
from translate import Translator, fix_markers, group_batches, markers

Report = Callable[[str, int], None]

TRANSLATIONS_NAME = "translations.json"
MAX_SEGMENTS = 3000
MAX_SEGMENT_CHARS = 5000
CONTAINER_TAGS = BLOCK | {
    "html", "body", "div", "section", "article", "main", "aside", "header", "footer", "nav",
    "ul", "ol", "dl", "table", "thead", "tbody", "tfoot", "tr", "details", "form", "figure",
    "fieldset", "button", "hr",
}
LEXICAL_BLOCKS = {
    "paragraph", "heading", "listitem", "quote", "tablecell", "callout",
    "collapsible-title", "collapsible-content",
}
LEXICAL_CONTAINERS = {"root", "list", "table", "tablerow", "collapsible-container", "layout-container", "layout-item"}
SKIP_KEYS = {
    "id", "slug", "url", "href", "src", "srcset", "image", "img", "icon", "icons", "__typename",
    "type", "key", "class", "classname", "style", "path", "hash", "version", "code", "pobcode",
    "buildcode", "link", "permalink", "thumbnail", "avatar", "email", "format", "mode", "direction",
    "tag", "listtype", "indent", "color", "mimetype", "locale", "lang", "routeid", "etag",
    "canonical", "embed", "video", "youtube", "twitch", "token", "cookie", "script",
}
WORDS_RE = re.compile(r"[A-Za-z]{2,}")
HTML_IN_STRING_RE = re.compile(r"</?(?:p|li|h[1-6]|ul|ol|div|span|strong|em|b|i|a|br)\b", re.I)


def _segment(template: str, slots: list[str]) -> dict[str, Any] | None:
    template = collapse(template)
    plain = collapse(re.sub(r"⟦/?\d+⟧", "", template))
    if len(plain) < 2 or len(plain) > MAX_SEGMENT_CHARS:
        return None
    if len(WORDS_RE.findall(plain)) < 1:
        return None
    return {"key": norm_key(plain), "en": plain, "src": template, "slots": slots}


# ---------------------------------------------------------------- HTML


def _has_text(node: Node) -> bool:
    return bool(text_content(node).strip())


def _unwrap(node: Node) -> Node:
    """Skip wrappers that hold exactly one text-bearing child and no own text (same rule as content.js)."""
    while True:
        own_text = any(child.tag == "#text" and child.data.strip() for child in node.children)
        with_text = [child for child in node.children if child.tag != "#text" and _has_text(child)]
        if own_text or len(with_text) != 1:
            return node
        node = with_text[0]


def _add_slot(parts: list[str], slots: list[str], raw: str) -> None:
    inner = collapse(raw)
    if not inner:
        parts.append(raw)
        return
    slots.append(inner)
    n = len(slots)
    lead = " " if raw[:1].isspace() else ""
    trail = " " if raw[-1:].isspace() else ""
    parts.append(f"{lead}⟦{n}⟧{inner}⟦/{n}⟧{trail}")


def _single_slot(template: str, slots: list[str]) -> tuple[str, list[str]]:
    if len(slots) == 1 and not collapse(re.sub(r"⟦1⟧.*⟦/1⟧", "", template)):
        return slots[0], []
    return template, slots


def _visible_text(node: Node) -> str:
    if node.tag == "#text":
        return node.data
    if node.tag == "br":
        return " "
    return "".join(_visible_text(child) for child in node.children)


def _is_bare_span(node: Node) -> bool:
    return node.tag == "span" and not node.attrs


def _html_template(node: Node) -> tuple[str, list[str]]:
    parts: list[str] = []
    slots: list[str] = []

    def emit(parent: Node) -> None:
        for child in parent.children:
            if child.tag == "#text":
                parts.append(child.data)
            elif child.tag == "br":
                parts.append(" ")
            elif _is_bare_span(child):
                emit(child)
            elif _has_text(child):
                _add_slot(parts, slots, _visible_text(child))

    emit(node)
    return _single_slot("".join(parts), slots)


def html_segments(html: str) -> list[dict[str, Any]]:
    tree = parse_html(html or "")
    container_below: dict[int, bool] = {}

    def mark(node: Node) -> bool:
        found = False
        for child in node.children:
            if child.tag == "#text":
                continue
            if mark(child) or child.tag in CONTAINER_TAGS:
                found = True
        container_below[id(node)] = found
        return found

    mark(tree)
    out: list[dict[str, Any]] = []

    def visit(node: Node) -> None:
        if node.tag == "#text":
            return
        if node.tag != "document" and not container_below[id(node)]:
            if _has_text(node):
                target = _unwrap(node)
                template, slots = _html_template(target)
                seg = _segment(template, slots)
                if seg:
                    out.append(seg)
            return
        for child in node.children:
            visit(child)

    visit(tree)
    return out


def _region(html: str) -> str:
    for tag in ("article", "main", "body"):
        match = re.search(rf"<{tag}\b", html, re.I)
        if match:
            end = html.lower().rfind(f"</{tag}>")
            return html[match.start(): end + len(tag) + 3] if end > match.start() else html[match.start():]
    return html


# ---------------------------------------------------------------- JSON state


def _lex_text(node: Any) -> str:
    if isinstance(node, dict):
        kind = node.get("type")
        if kind == "linebreak":
            return " "
        if kind in ("text", "embed") and isinstance(node.get("text"), str):
            return node["text"]
        return "".join(_lex_text(child) for child in node.get("children") or [])
    if isinstance(node, list):
        return "".join(_lex_text(item) for item in node)
    return ""


def _lexical_segment(block: dict[str, Any]) -> dict[str, Any] | None:
    parts: list[str] = []
    slots: list[str] = []
    for child in block.get("children") or []:
        if not isinstance(child, dict):
            continue
        kind = child.get("type")
        if kind in LEXICAL_BLOCKS or kind in LEXICAL_CONTAINERS:
            continue
        if kind == "linebreak":
            parts.append(" ")
            continue
        text = _lex_text(child)
        if kind == "text" and not int(child.get("format") or 0):
            parts.append(text)
        else:
            _add_slot(parts, slots, text)
    return _segment(*_single_slot("".join(parts), slots))


def _looks_like_prose(text: str) -> bool:
    stripped = text.strip()
    if len(stripped) < 8 or "://" in stripped or stripped.startswith(("/", "{", "[", "data:")):
        return False
    return len(WORDS_RE.findall(stripped)) >= 2 and " " in stripped


def json_segments(obj: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []

    def take_string(value: str) -> None:
        stripped = value.strip()
        if stripped[:1] in "{[" and stripped[-1:] in "}]":
            try:
                walk(json.loads(stripped))
                return
            except (json.JSONDecodeError, RecursionError):
                pass
        if HTML_IN_STRING_RE.search(value):
            out.extend(html_segments(value))
            return
        if not _looks_like_prose(value):
            return
        for para in re.split(r"\n\s*\n|\n", value):
            seg = _segment(para, [])
            if seg and _looks_like_prose(para):
                out.append(seg)

    def walk(node: Any, depth: int = 0) -> None:
        if depth > 60 or len(out) > MAX_SEGMENTS * 2:
            return
        if isinstance(node, dict):
            kind = node.get("type")
            if kind in LEXICAL_BLOCKS and isinstance(node.get("children"), list):
                seg = _lexical_segment(node)
                if seg:
                    out.append(seg)
                for child in node["children"]:
                    if isinstance(child, dict) and (child.get("type") in LEXICAL_BLOCKS or child.get("type") in LEXICAL_CONTAINERS):
                        walk(child, depth + 1)
                return
            for key, value in node.items():
                if str(key).lower() in SKIP_KEYS:
                    continue
                if isinstance(value, str):
                    take_string(value)
                else:
                    walk(value, depth + 1)
        elif isinstance(node, list):
            for item in node:
                if isinstance(item, str):
                    take_string(item)
                else:
                    walk(item, depth + 1)

    walk(obj)
    return out


# ---------------------------------------------------------------- public API


def _app_states(html: str) -> Iterable[Any]:
    ctx = remix_context(html)
    if ctx:
        loaders = (ctx.get("state") or {}).get("loaderData") or {}
        for name, value in loaders.items():
            # "root" holds the site-wide menus; sibling keys of "post" hold other articles.
            if name == "root":
                continue
            yield value.get("post") if isinstance(value, dict) and "post" in value else value
    data = next_data(html)
    if data:
        yield data.get("props", data)


def extract_segments(html: str, glossary: Glossary | None = None) -> list[dict[str, Any]]:
    """Unique translatable segments from page HTML and embedded app state, page text first."""
    found: list[dict[str, Any]] = []
    found.extend(html_segments(_region(html)))
    for state in _app_states(html):
        found.extend(json_segments(state))
    unique: dict[str, dict[str, Any]] = {}
    for seg in found:
        key = seg["key"]
        if key in unique:
            if seg["slots"] and not unique[key]["slots"]:
                unique[key] = seg
            continue
        if glossary is not None and glossary.resolve(seg["en"]):
            continue
        unique[key] = seg
        if len(unique) >= MAX_SEGMENTS:
            break
    return list(unique.values())


def translations_path(guide_dir: Path) -> Path:
    return guide_dir / TRANSLATIONS_NAME


def load_translations(guide_dir: Path) -> dict[str, Any]:
    data = load_json(translations_path(guide_dir), {})
    return data if isinstance(data, dict) else {}


def translate_segments(
    segments: list[dict[str, Any]],
    dictionary: Dictionary,
    cache: TranslationCache,
    translator: Translator,
    report: Report | None = None,
    *,
    ignore_cache: bool = False,
) -> tuple[dict[str, dict[str, Any]], int, int]:
    """Return (entries, translated, cached). Progress goes from 20% to 90%."""
    model = "identity" if translator.identity else translator.model
    skip_cache = ignore_cache or bool(getattr(translator, "ignore_cache", False))
    entries: dict[str, dict[str, Any]] = {}
    pending: list[dict[str, Any]] = []
    cached_count = 0
    total = max(len(segments), 1)

    def done(seg: dict[str, Any], ru: str) -> None:
        entry = {"en": seg["en"], "src": seg["src"], "ru": fix_markers(seg["src"], ru)}
        if seg["slots"] and markers(entry["ru"]):
            entry["slots"] = seg["slots"]
        entries[seg["key"]] = entry

    for seg in segments:
        seg["digest"] = block_hash("overlay\0" + seg["src"], model)
        hit = None if skip_cache else cache.get(seg["digest"])
        if translator.identity:
            done(seg, seg["src"])
            if hit is None:
                cache.put(seg["digest"], seg["src"], seg["src"], model)
        elif hit is not None:
            done(seg, hit)
            cached_count += 1
        else:
            pending.append(seg)

    finished = len(segments) - len(pending)
    translated = 0
    for group in group_batches([{"text": seg["src"]} for seg in pending]):
        batch = [pending[i] for i in group]
        if report:
            report(f"translate block {finished + 1}/{len(segments)}", 20 + int(70 * finished / total))
        items = [(seg["src"], dictionary.terms_in(seg["en"])) for seg in batch]
        results = translator.translate_batch(items)
        if len(results) != len(batch):
            results = [translator.translate_block(text, terms) for text, terms in items]
        for seg, ru in zip(batch, results):
            cache.put(seg["digest"], seg["src"], ru, model)
            done(seg, ru)
            translated += 1
            finished += 1
        cache.save()
        if report:
            report(f"translate block {finished}/{len(segments)}", 20 + int(70 * finished / total))
    return entries, translated, cached_count


def save_translations(
    guide_dir: Path,
    *,
    guide_id: str,
    url: str,
    model: str,
    generated: str,
    entries: dict[str, dict[str, Any]],
) -> Path:
    path = translations_path(guide_dir)
    save_json(
        path,
        {
            "version": 1,
            "id": guide_id,
            "url": url,
            "model": model,
            "generated": generated,
            "entries": entries,
        },
    )
    return path


def overlay_entries(data: dict[str, Any]) -> Iterable[tuple[str, Any]]:
    """Compact form for translations_data.js: key -> ru, or [ru, slot1_en, slot2_en, ...]."""
    for key, entry in (data.get("entries") or {}).items():
        if not isinstance(entry, dict):
            continue
        ru = entry.get("ru")
        if not isinstance(ru, str) or not ru.strip():
            continue
        slots = entry.get("slots")
        if isinstance(slots, list) and slots and markers(ru):
            yield key, [ru, *[str(s) for s in slots]]
        else:
            yield key, ru
