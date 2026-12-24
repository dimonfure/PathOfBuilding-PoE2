"""Load EN<->RU pairs from existing L10n TSV files."""

from __future__ import annotations

import re
from pathlib import Path

MECHANIC_TERMS = {
    "increased": "увеличение",
    "more": "больше",
}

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


class Dictionary:
    def __init__(self, exact_path: Path, stats_path: Path | None = None) -> None:
        self.exact = _load_tsv(exact_path)
        self.stats = _load_tsv(stats_path) if stats_path else {}
        self.exact_lower = {k.lower(): (k, v) for k, v in self.exact.items()}
        for en, ru in MECHANIC_TERMS.items():
            self.exact.setdefault(en, ru)
            self.exact_lower.setdefault(en, (en, ru))
        self._keys_by_len = sorted(self.exact.keys(), key=len, reverse=True)
        self._stat_keys = sorted(self.stats.keys(), key=len, reverse=True)

    def lookup(self, english: str) -> str | None:
        if english in self.exact:
            return self.exact[english]
        hit = self.exact_lower.get(english.lower())
        return hit[1] if hit else None

    def terms_in(self, text: str, limit: int = 40) -> list[tuple[str, str]]:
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
        for en, ru in MECHANIC_TERMS.items():
            if en not in seen and _contains_term(text, en):
                found.append((en, ru))
                seen.add(en)
        if self.stats and ("%" in text or re.search(r"\d", text)):
            normalized = re.sub(r"\d+(?:\.\d+)?", "#", text)
            for key in self._stat_keys:
                if len(found) >= limit + 10:
                    break
                if key in normalized and key not in seen:
                    found.append((key, self.stats[key]))
                    seen.add(key)
        return found


def _contains_term(text: str, term: str) -> bool:
    if " " in term or any(ch in term for ch in "%:+-"):
        return term.lower() in text.lower()
    pattern = _WORD_RE_CACHE.get(term)
    if pattern is None:
        pattern = re.compile(r"(?<!\w)" + re.escape(term) + r"(?!\w)", re.IGNORECASE)
        _WORD_RE_CACHE[term] = pattern
    return pattern.search(text) is not None
