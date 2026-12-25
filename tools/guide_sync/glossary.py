"""Glossary lookups shared by pre-translation and the browser overlay payload.

The browser content script (extension/content.js) implements the same `norm_key`,
`stat_key` and template filling, so a text resolved here at sync time is resolved
identically in the live page without calling the LLM.
"""

from __future__ import annotations

import re
from typing import Any

from dictionary import MECHANIC_TERMS, STOPWORDS, Dictionary

ZERO_WIDTH_RE = re.compile("[\u200b-\u200d\ufeff]")
WS_RE = re.compile(r"\s+")
LATIN_RE = re.compile(r"[A-Za-z]")
# Same number/range capture as Modules/L10n.lua normalizeStatAndCapture.
STAT_NUMBER_RE = re.compile(
    r"\(\s*[+-]?\d+(?:\.\d+)?\s*[-\u2013]+\s*[+-]?\d+(?:\.\d+)?\s*\)|\d+(?:\.\d+)?"
)
ROMAN_SUFFIX_RE = re.compile(r"^(.*\S)\s+(I{1,3}|IV|V)$")
MAX_KEY_CHARS = 600


def collapse(text: str) -> str:
    return WS_RE.sub(" ", ZERO_WIDTH_RE.sub("", text or "")).strip()


def norm_key(text: str) -> str:
    """Whitespace- and case-insensitive key used to match live page text."""
    return collapse(text).lower()


def stat_key(text: str) -> tuple[str, list[str]]:
    """Replace numbers and (min-max) ranges with '#', return the lowercase key and the tokens."""
    tokens: list[str] = []

    def repl(match: re.Match[str]) -> str:
        tokens.append(match.group(0))
        return "#"

    return norm_key(STAT_NUMBER_RE.sub(repl, collapse(text))), tokens


def apply_stat_template(template: str, tokens: list[str]) -> str:
    it = iter(tokens)
    return re.sub("#", lambda _m: next(it, "#"), template)


def compile_stat_templates(stats: dict[str, str]) -> dict[str, str]:
    """ru_stats.tsv rows keyed exactly as stat_key() produces them for live text."""
    compiled: dict[str, str] = {}
    for key, value in stats.items():
        if not value or not LATIN_RE.search(key) or len(key) > MAX_KEY_CHARS:
            continue
        compiled.setdefault(norm_key(key), value)
    return compiled


def compile_exact(exact: dict[str, str]) -> dict[str, str]:
    compiled: dict[str, str] = {}
    for key, value in exact.items():
        text = collapse(key)
        if len(text) < 2 or len(text) > MAX_KEY_CHARS or not value or value == key:
            continue
        if not LATIN_RE.search(text) or text.lower() in STOPWORDS or text.lower() in MECHANIC_TERMS:
            continue
        compiled[text] = value
    return compiled


def lookup_stat(stats: dict[str, str], text: str) -> str | None:
    key, tokens = stat_key(text)
    if not key:
        return None
    template = stats.get(key)
    if template is not None:
        return apply_stat_template(template, tokens)
    if key.startswith("+"):
        template = stats.get(key[1:])
        if template is not None:
            return "+" + apply_stat_template(template, tokens)
    return None


class Glossary:
    """Exact names + numeric stat templates, as shipped to the overlay."""

    def __init__(self, exact: dict[str, str], stats: dict[str, str]) -> None:
        self.exact = exact
        self.stats = stats
        self.lower = {key.lower(): value for key, value in exact.items()}

    @classmethod
    def from_dictionary(cls, dictionary: Dictionary) -> "Glossary":
        return cls(compile_exact(dictionary.exact), compile_stat_templates(dictionary.stats))

    def lookup_exact(self, text: str) -> str | None:
        core = collapse(text)
        if len(core) < 2 or not LATIN_RE.search(core):
            return None
        hit = self.exact.get(core) or self.lower.get(core.lower())
        if hit:
            return hit
        match = ROMAN_SUFFIX_RE.match(core)
        if match:
            base = self.exact.get(match.group(1)) or self.lower.get(match.group(1).lower())
            if base:
                return f"{base} {match.group(2)}"
        if core[-1] in ":.?" and len(core) > 2:
            base = self.lower.get(core[:-1].rstrip().lower())
            if base:
                return base + core[-1]
        return None

    def resolve(self, text: str) -> str | None:
        return self.lookup_exact(text) or lookup_stat(self.stats, text)

    def payload(self) -> dict[str, Any]:
        return {"version": 1, "exact": self.exact, "stats": self.stats}
