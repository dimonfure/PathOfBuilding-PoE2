"""Split HTML into translatable blocks and restore translated text."""

from __future__ import annotations

import hashlib
import re
from html import escape, unescape

from htmltree import BLOCK, VOID, Node, parse_html, serialize, text_content

PLACEHOLDER_RE = re.compile(r"⟦/?[A-Z]+?\d+⟧")
TERM_MARK_RE = re.compile(r"@@TERM\d+@@")


def block_hash(text: str, model: str = "") -> str:
    payload = f"{model}\0{text}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def extract_blocks(html: str) -> tuple[Node, list[dict]]:
    tree = parse_html(html)
    blocks: list[dict] = []

    def visit(node: Node) -> None:
        if node.tag in BLOCK:
            source = _inner_with_placeholders(node)
            plain = _plain(source)
            if plain:
                blocks.append(
                    {
                        "index": len(blocks),
                        "tag": node.tag,
                        "source": source,
                        "plain": plain,
                        "node": node,
                        "maps": _placeholder_maps(node),
                    }
                )
            return
        for child in node.children:
            visit(child)

    visit(tree)
    if not blocks:
        plain = text_content(tree).strip()
        if plain:
            blocks.append(
                {
                    "index": 0,
                    "tag": "body",
                    "source": plain,
                    "plain": plain,
                    "node": tree,
                    "maps": {},
                }
            )
    return tree, blocks


def llm_text(block: dict) -> str:
    """Clean English for the translator: no image/link placeholders."""
    source = block.get("source") or ""
    text = PLACEHOLDER_RE.sub(" ", source)
    text = TERM_MARK_RE.sub(" ", text)
    return re.sub(r"\s+", " ", unescape(text)).strip()


def apply_translation(block: dict, translated: str, terms: list[tuple[str, str]]) -> None:
    restored = restore_block_html(block, translated)
    annotated = annotate_terms(restored, terms)
    node: Node = block["node"]
    fragment = parse_html(f"<wrap>{annotated}</wrap>")
    wrap = next((child for child in fragment.children if child.tag == "wrap"), None)
    if wrap is None:
        node.children = [Node("#text", data=translated)]
        return
    node.children = wrap.children


def restore_block_html(block: dict, translated: str) -> str:
    maps: dict[str, str] = block.get("maps") or {}
    originals = PLACEHOLDER_RE.findall(block["source"])
    present = set(PLACEHOLDER_RE.findall(translated or ""))
    if originals and any(token not in present for token in originals):
        translated = _rebuild_with_placeholders(block, translated or "")

    def repl(match: re.Match[str]) -> str:
        token = match.group(0)
        if token.startswith("⟦/"):
            open_token = "⟦" + token[2:]
            return _closing_tag(maps.get(open_token, ""))
        html = maps.get(token, token)
        if token.startswith("⟦IMG"):
            return html
        return _opening_tag(html)

    restored = PLACEHOLDER_RE.sub(repl, translated)
    return restored.replace("\n", "<br>")


def _rebuild_with_placeholders(block: dict, translated: str) -> str:
    """Keep the translation and put original images/links back in source order."""
    source = block.get("source") or ""
    pieces: list[str] = []
    last = 0
    tokens = list(PLACEHOLDER_RE.finditer(source))
    clean = PLACEHOLDER_RE.sub("", translated).strip() or translated.strip()
    if not tokens:
        return clean
    # Keep translated prose, then original media/link markers so images survive.
    pieces.append(clean)
    for match in tokens:
        pieces.append(match.group(0))
    return "".join(pieces)


def annotate_terms(html_text: str, terms: list[tuple[str, str]]) -> str:
    if not terms:
        return html_text
    parts = re.split(r"(<[^>]+>)", html_text)
    ordered = sorted(
        ((en, ru) for en, ru in terms if en and ru and len(en) >= 4),
        key=lambda item: max(len(item[0]), len(item[1])),
        reverse=True,
    )
    for i, part in enumerate(parts):
        if part.startswith("<"):
            continue
        text = part
        holders: list[str] = []
        for en, ru in ordered:
            for needle in (ru, en):
                if not needle or len(needle) < 2:
                    continue
                pattern = _term_pattern(needle)
                if not pattern.search(text):
                    continue
                token = f"@@TERM{len(holders)}@@"
                span = (
                    f'<span class="l10n-term" title="{escape(en, quote=True)}">'
                    f"{escape(ru)}</span>"
                )
                text = pattern.sub(token, text)
                holders.append(span)
        for idx, span in enumerate(holders):
            text = text.replace(f"@@TERM{idx}@@", span)
        parts[i] = text
    return "".join(parts)


def _term_pattern(needle: str) -> re.Pattern[str]:
    flags = re.IGNORECASE if needle.isascii() else 0
    escaped = re.escape(needle)
    return re.compile(r"(?<!\w)" + escaped + r"(?!\w)", flags)


def render_tree(tree: Node) -> str:
    return serialize(tree)


def _inner_with_placeholders(node: Node) -> str:
    counters = {"IMG": 0, "A": 0, "T": 0}
    chunks: list[str] = []

    def emit(child: Node) -> None:
        if child.tag == "#text":
            chunks.append(child.data)
            return
        if child.tag == "img":
            counters["IMG"] += 1
            chunks.append(f"⟦IMG{counters['IMG']}⟧")
            return
        if child.tag == "br":
            chunks.append("\n")
            return
        if child.tag == "a":
            counters["A"] += 1
            n = counters["A"]
            chunks.append(f"⟦A{n}⟧")
            for nested in child.children:
                emit(nested)
            chunks.append(f"⟦/A{n}⟧")
            return
        if child.tag in VOID:
            return
        counters["T"] += 1
        n = counters["T"]
        chunks.append(f"⟦T{n}⟧")
        for nested in child.children:
            emit(nested)
        chunks.append(f"⟦/T{n}⟧")

    for child in node.children:
        emit(child)
    return "".join(chunks).strip()


def _plain(source: str) -> str:
    text = PLACEHOLDER_RE.sub(" ", source)
    return re.sub(r"\s+", " ", unescape(text)).strip()


def _placeholder_maps(node: Node) -> dict[str, str]:
    counters = {"IMG": 0, "A": 0, "T": 0}
    maps: dict[str, str] = {}

    def emit(child: Node) -> None:
        if child.tag in {"#text", "br"}:
            return
        if child.tag == "img":
            counters["IMG"] += 1
            maps[f"⟦IMG{counters['IMG']}⟧"] = serialize(child)
            return
        if child.tag == "a":
            counters["A"] += 1
            n = counters["A"]
            maps[f"⟦A{n}⟧"] = serialize(child)
            for nested in child.children:
                emit(nested)
            return
        if child.tag in VOID:
            return
        counters["T"] += 1
        n = counters["T"]
        maps[f"⟦T{n}⟧"] = serialize(child)
        for nested in child.children:
            emit(nested)

    for child in node.children:
        emit(child)
    return maps


def _closing_tag(open_html: str) -> str:
    match = re.match(r"<([a-zA-Z0-9]+)", open_html)
    if not match:
        return ""
    return f"</{match.group(1)}>"


def _opening_tag(open_html: str) -> str:
    match = re.match(r"<[^>]+>", open_html)
    return match.group(0) if match else open_html
