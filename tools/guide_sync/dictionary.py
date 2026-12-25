"""Load EN<->RU pairs from existing L10n TSV files."""

from __future__ import annotations

import re
from pathlib import Path

MECHANIC_TERMS = {
    "increased": "увеличение",
    "more": "больше",
}

# Common English words that appear as TSV keys but must never be auto-matched.
STOPWORDS = {
    "a", "an", "the", "and", "or", "but", "if", "of", "to", "in", "on", "for",
    "with", "from", "that", "this", "these", "those", "have", "has", "had",
    "your", "you", "more", "less", "than", "then", "them", "they", "their",
    "there", "here", "when", "what", "which", "while", "will", "would", "can",
    "could", "should", "into", "over", "after", "before", "about", "also",
    "just", "only", "very", "such", "each", "other", "some", "any", "all",
    "not", "are", "was", "were", "been", "being", "its", "it's", "use", "used",
    "using", "make", "made", "like", "well", "also", "into", "onto",
}

MIN_TERM_LEN = 4
_WORD_RE_CACHE: dict[str, re.Pattern[str]] = {}


def _load_tsv(path: Path) -> dict[str, str]:
    pairs: dict[str, str] = {}
    if not path.is_file():
        return pairs
    with path.open(encoding="utf-8") as fh:
        for raw in fh:
            line = raw.rstrip("\n")
            if not line or line.startswith("#") and "\t" not in line:
                continue
            if "\t" not in line:
                continue
            en, ru = line.split("\t", 1)
            en = en.strip()
            ru = ru.strip()
            if en and ru:
                pairs[en] = ru
    return pairs


def is_glossary_key(term: str) -> bool:
    """Return True when a TSV key is safe to auto-match in guide text."""
    text = (term or "").strip()
    if len(text) < MIN_TERM_LEN:
        return False
    if text.lower() in STOPWORDS:
        return False
    if text.isascii() and text.isalpha() and text.lower() in STOPWORDS:
        return False
    return True


class Dictionary:
    def __init__(
        self,
        exact_path: Path,
        stats_path: Path | None = None,
        overrides: list[tuple[str, str]] | None = None,
    ) -> None:
        self.exact = _load_tsv(exact_path)
        self.stats = _load_tsv(stats_path) if stats_path else {}
        # Mandatory [TERMS] from guide_translation_instructions.txt beat bulk TSV rows
        # (ru_exact.tsv maps Huntress to Охотница, while ru.lua uses Копейщица).
        self.overrides = [(en, ru) for en, ru in (overrides or []) if en and ru]
        if self.overrides:
            wanted = {en.lower() for en, _ru in self.overrides}
            for key in [k for k in self.exact if k.lower() in wanted]:
                del self.exact[key]
            for en, ru in self.overrides:
                self.exact[en] = ru
        self.exact_lower = {k.lower(): (k, v) for k, v in self.exact.items()}
        self.exact.setdefault("increased", MECHANIC_TERMS["increased"])
        self.exact_lower.setdefault("increased", ("increased", MECHANIC_TERMS["increased"]))
        self._keys_by_len = sorted(
            (key for key in self.exact if is_glossary_key(key) or " " in key),
            key=len,
            reverse=True,
        )
        self._stat_keys = sorted(
            (key for key in self.stats if is_glossary_key(key) or "#" in key),
            key=len,
            reverse=True,
        )

    def lookup(self, english: str) -> str | None:
        if english in self.exact:
            return self.exact[english]
        hit = self.exact_lower.get(english.lower())
        return hit[1] if hit else None

    def terms_in(self, text: str, limit: int = 25) -> list[tuple[str, str]]:
        if not text:
            return []
        found: list[tuple[str, str]] = []
        seen: set[str] = set()
        lower = text.lower()
        for key in self._keys_by_len:
            if len(found) >= limit:
                break
            needle = key.lower()
            if needle not in lower:
                continue
            if not _contains_term(text, key):
                continue
            ru = self.exact[key]
            marker = key.lower()
            if marker in seen:
                continue
            seen.add(marker)
            found.append((key, ru))
        if "increased" not in seen and _contains_term(text, "increased"):
            found.append(("increased", MECHANIC_TERMS["increased"]))
            seen.add("increased")
        if self.stats and ("%" in text or re.search(r"\d", text)):
            normalized = re.sub(r"\d+(?:\.\d+)?", "#", text)
            for key in self._stat_keys:
                if len(found) >= limit:
                    break
                if key.lower() in seen:
                    continue
                if _contains_term(normalized, key) or (("#" in key or " " in key) and key.lower() in normalized.lower()):
                    if "#" in key or " " in key:
                        if key.lower() not in normalized.lower():
                            continue
                    found.append((key, self.stats[key]))
                    seen.add(key.lower())
        return found[:limit]


def _contains_term(text: str, term: str) -> bool:
    if not term:
        return False
    pattern = _WORD_RE_CACHE.get(term)
    if pattern is None:
        escaped = re.escape(term)
        if " " in term or any(ch in term for ch in "%:+-#"):
            pattern = re.compile(r"(?<!\w)" + escaped + r"(?!\w)", re.IGNORECASE)
        else:
            pattern = re.compile(r"\b" + escaped + r"\b", re.IGNORECASE)
        _WORD_RE_CACHE[term] = pattern
    return pattern.search(text) is not None
