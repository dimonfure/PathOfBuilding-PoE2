"""Minimal HTML tree used to keep layout while translating text blocks."""

from __future__ import annotations

from html.parser import HTMLParser
from html import escape
from typing import Iterable

VOID = {
    "area", "base", "br", "col", "embed", "hr", "img", "input",
    "link", "meta", "param", "source", "track", "wbr",
}
SKIP = {
    "script", "style", "noscript", "svg", "iframe", "object", "embed",
    "input", "textarea", "select", "base",
}
BLOCK = {
    "p", "h1", "h2", "h3", "h4", "h5", "h6", "li", "td", "th",
    "figcaption", "blockquote", "dt", "dd", "summary", "pre",
    "caption", "legend", "label",
}


class Node:
    __slots__ = ("tag", "attrs", "children", "data")

    def __init__(self, tag: str, attrs: list[tuple[str, str | None]] | None = None, data: str = "") -> None:
        self.tag = tag
        self.attrs = list(attrs or [])
        self.children: list[Node] = []
        self.data = data

    def attr(self, name: str, default: str = "") -> str:
        for key, value in self.attrs:
            if key == name:
                return value or default
        return default

    def set_attr(self, name: str, value: str) -> None:
        for i, (key, _) in enumerate(self.attrs):
            if key == name:
                self.attrs[i] = (name, value)
                return
        self.attrs.append((name, value))


class TreeBuilder(HTMLParser):
    def __init__(self, skip: set[str] | None = None) -> None:
        super().__init__(convert_charrefs=True)
        self.root = Node("document")
        self.stack = [self.root]
        self._skip = 0
        self.skip_tags = skip if skip is not None else SKIP

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.lower()
        if self._skip:
            if tag in self.skip_tags:
                self._skip += 1
            return
        if tag in self.skip_tags:
            if tag not in VOID:
                self._skip = 1
            return
        node = Node(tag, attrs)
        self.stack[-1].children.append(node)
        if tag not in VOID:
            self.stack.append(node)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if self._skip:
            if tag in self.skip_tags:
                self._skip -= 1
            return
        for i in range(len(self.stack) - 1, 0, -1):
            if self.stack[i].tag == tag:
                del self.stack[i:]
                break

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag.lower() not in VOID and self.stack[-1].tag == tag.lower():
            self.stack.pop()

    def handle_data(self, data: str) -> None:
        if self._skip or data == "":
            return
        self.stack[-1].children.append(Node("#text", data=data))

    def handle_comment(self, data: str) -> None:
        return


def parse_html(html: str, *, skip: set[str] | None = None) -> Node:
    builder = TreeBuilder(skip=skip)
    builder.feed(html)
    builder.close()
    return builder.root


def serialize(node: Node) -> str:
    if node.tag == "#text":
        return escape(node.data, quote=False)
    if node.tag == "document":
        return "".join(serialize(child) for child in node.children)
    attrs = "".join(
        f' {key}' if value is None else f' {key}="{escape(value, quote=True)}"'
        for key, value in node.attrs
    )
    if node.tag in VOID:
        return f"<{node.tag}{attrs}>"
    inner = "".join(serialize(child) for child in node.children)
    return f"<{node.tag}{attrs}>{inner}</{node.tag}>"


def walk(node: Node) -> Iterable[Node]:
    yield node
    for child in node.children:
        yield from walk(child)


def text_content(node: Node) -> str:
    parts: list[str] = []
    for item in walk(node):
        if item.tag == "#text":
            parts.append(item.data)
    return "".join(parts)


def find_first(node: Node, tag: str) -> Node | None:
    tag = tag.lower()
    for item in walk(node):
        if item.tag == tag:
            return item
    return None


def find_all(node: Node, tag: str) -> list[Node]:
    tag = tag.lower()
    return [item for item in walk(node) if item.tag == tag]
