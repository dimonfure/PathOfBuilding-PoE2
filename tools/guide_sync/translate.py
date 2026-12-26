"""OpenAI-compatible translator with glossary injection and batching."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from typing import TYPE_CHECKING, Any, Callable

from instructions import DEFAULT_SYSTEM_PROMPT

if TYPE_CHECKING:
    from ollama import OllamaSession

Progress = Callable[[str], None]

BATCH_CHAR_LIMIT = 1800
LATIN_RE = re.compile(r"[A-Za-z]")
CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]")
NUMBERED_RE = re.compile(r"^\s*\[(\d+)\]\s*(.*)$")
MARKER_RE = re.compile(r"⟦(/?)(\d+)⟧")


def latin_ratio(text: str) -> float:
    latin = len(LATIN_RE.findall(text or ""))
    cyr = len(CYRILLIC_RE.findall(text or ""))
    total = latin + cyr
    if total == 0:
        return 0.0
    return latin / total


def looks_untranslated(text: str) -> bool:
    sample = (text or "").strip()
    return len(sample) > 30 and latin_ratio(sample) > 0.60


def group_batches(items: list[dict[str, Any]], limit: int = BATCH_CHAR_LIMIT) -> list[list[int]]:
    """Group consecutive short blocks into batches of about 1600-2000 chars."""
    batches: list[list[int]] = []
    current: list[int] = []
    size = 0
    for idx, item in enumerate(items):
        text = str(item.get("text") or "")
        extra = len(text) + 8
        if current and size + extra > limit:
            batches.append(current)
            current = []
            size = 0
        current.append(idx)
        size += extra
        if size >= limit:
            batches.append(current)
            current = []
            size = 0
    if current:
        batches.append(current)
    return batches


def parse_numbered_batch(raw: str, expected: int) -> list[str] | None:
    lines = (raw or "").replace("\r\n", "\n").split("\n")
    found: dict[int, list[str]] = {}
    current: int | None = None
    for line in lines:
        match = NUMBERED_RE.match(line)
        if match:
            current = int(match.group(1))
            found[current] = [match.group(2)]
            continue
        if current is not None:
            found[current].append(line)
    if len(found) != expected or any(i not in found for i in range(1, expected + 1)):
        return None
    return ["\n".join(found[i]).strip() for i in range(1, expected + 1)]


def markers(text: str) -> list[str]:
    return [m.group(0) for m in MARKER_RE.finditer(text or "")]


def strip_markers(text: str) -> str:
    return re.sub(r"[ \t]{2,}", " ", MARKER_RE.sub("", text or "")).strip()


def fix_markers(source: str, translated: str) -> str:
    """Keep ⟦n⟧…⟦/n⟧ only when the model returned every source pair exactly once and balanced."""
    expected = markers(source)
    if not expected:
        return strip_markers(translated)
    got = markers(translated)
    if sorted(got) != sorted(expected):
        return strip_markers(translated)
    open_at: dict[str, int] = {}
    for m in MARKER_RE.finditer(translated):
        n = m.group(2)
        if m.group(1):
            if n not in open_at or open_at[n] > m.start():
                return strip_markers(translated)
        else:
            open_at[n] = m.start()
    return translated.strip()


class Translator:
    def __init__(
        self,
        config: dict[str, Any],
        identity: bool = False,
        *,
        system_prompt: str | None = None,
        session: "OllamaSession | None" = None,
        ignore_cache: bool = False,
    ) -> None:
        self.base_url = str(config.get("base_url") or "http://localhost:11434/v1").rstrip("/")
        self.model = str(config.get("model") or "qwen2.5:14b")
        self.api_key = str(config.get("api_key") or "")
        timeout = config.get("timeout")
        self.timeout = 120 if timeout is None else int(timeout)
        temperature = config.get("temperature")
        self.temperature = 0.2 if temperature is None else float(temperature)
        self.identity = identity
        self.ignore_cache = ignore_cache
        self.system_prompt = (system_prompt or "").strip() or DEFAULT_SYSTEM_PROMPT
        self.session = session

    def translate_block(self, text: str, terms: list[tuple[str, str]]) -> str:
        if self.identity or not text.strip():
            return text
        translated = self._complete(self._prompt(text, terms, glossary=True))
        if looks_untranslated(translated):
            translated = self._complete(self._prompt(text, [], glossary=False))
        return translated

    def translate_batch(self, items: list[tuple[str, list[tuple[str, str]]]]) -> list[str]:
        if self.identity:
            return [text for text, _terms in items]
        if len(items) == 1:
            return [self.translate_block(items[0][0], items[0][1])]
        numbered = []
        glossary_terms: list[tuple[str, str]] = []
        seen: set[str] = set()
        for i, (text, terms) in enumerate(items, start=1):
            numbered.append(f"[{i}] {text}")
            for en, ru in terms:
                key = en.lower()
                if key not in seen:
                    seen.add(key)
                    glossary_terms.append((en, ru))
        prompt = self._prompt("\n".join(numbered), glossary_terms[:25], glossary=True, batch=True)
        raw = self._complete(prompt)
        parsed = parse_numbered_batch(raw, len(items))
        if parsed is None:
            return [self.translate_block(text, terms) for text, terms in items]
        out: list[str] = []
        for (source, terms), translated in zip(items, parsed):
            if looks_untranslated(translated):
                translated = self.translate_block(source, [])
            out.append(translated)
        return out

    def _prompt(
        self,
        text: str,
        terms: list[tuple[str, str]],
        *,
        glossary: bool,
        batch: bool = False,
    ) -> str:
        prompt = (
            "Translate this Path of Exile 2 guide fragment into Russian.\n"
            "Rules: increased = увеличение; more = больше.\n"
            "Do not add comments. Return only the translation.\n"
        )
        if "⟦" in text:
            prompt += "Keep every ⟦n⟧…⟦/n⟧ marker pair around the translation of the same fragment.\n"
        if batch:
            prompt += "Keep the [1], [2], ... numbering. Translate each item separately.\n"
        if glossary and terms:
            prompt += "Glossary:\n"
            prompt += "\n".join(f"{en} = {ru}" for en, ru in terms[:25])
            prompt += "\n"
        prompt += "\nText:\n" + text
        return prompt

    def _complete(self, prompt: str) -> str:
        url = self.base_url + "/chat/completions"
        payload = {
            "model": self.model,
            "temperature": self.temperature,
            "messages": [
                {"role": "system", "content": self.system_prompt},
                {"role": "user", "content": prompt},
            ],
        }
        body = json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        if self.session is not None:
            self.session.ensure()
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                raw = resp.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            raise RuntimeError(f"Translator HTTP {exc.code}: {exc.reason}") from exc
        except TimeoutError as exc:
            raise RuntimeError(f"Translator timed out after {self.timeout}s") from exc
        except urllib.error.URLError as exc:
            reason = getattr(exc, "reason", exc)
            if isinstance(reason, TimeoutError) or "timed out" in str(reason).lower():
                raise RuntimeError(f"Translator timed out after {self.timeout}s") from exc
            raise RuntimeError(f"Translator request failed: {reason}") from exc
        except OSError as exc:
            raise RuntimeError(f"Translator request failed: {exc}") from exc
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise RuntimeError("Translator returned a non-JSON response") from exc
        try:
            return str(data["choices"][0]["message"]["content"]).strip()
        except (KeyError, IndexError, TypeError) as exc:
            raise RuntimeError(f"Unexpected translator response: {data!r}") from exc
