"""OpenAI-compatible translator with glossary injection."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any, Callable

Progress = Callable[[str], None]


class Translator:
    def __init__(self, config: dict[str, Any], identity: bool = False) -> None:
        self.base_url = str(config.get("base_url") or "http://localhost:11434/v1").rstrip("/")
        self.model = str(config.get("model") or "qwen2.5:14b")
        self.api_key = str(config.get("api_key") or "")
        self.timeout = int(config.get("timeout") or 120)
        self.temperature = float(config.get("temperature") or 0.2)
        self.identity = identity

    def translate_block(self, text: str, terms: list[tuple[str, str]]) -> str:
        if self.identity or not text.strip():
            return text
        glossary = "\n".join(f"- {en} = {ru}" for en, ru in terms)
        prompt = (
            "Translate this Path of Exile 2 guide fragment into Russian.\n"
            "Keep placeholders such as ⟦IMG1⟧, ⟦A1⟧, ⟦/A1⟧, ⟦T1⟧ unchanged.\n"
            "Use the exact official Russian names from the glossary.\n"
            "Rules: increased = увеличение; more = больше.\n"
            "Do not add comments. Return only the translation.\n"
        )
        if glossary:
            prompt += "Glossary:\n" + glossary + "\n"
        prompt += "\nText:\n" + text
        return self._complete(prompt)

    def _complete(self, prompt: str) -> str:
        url = self.base_url + "/chat/completions"
        payload = {
            "model": self.model,
            "temperature": self.temperature,
            "messages": [
                {
                    "role": "system",
                    "content": "You are a Path of Exile 2 translator. Follow the glossary exactly.",
                },
                {"role": "user", "content": prompt},
            ],
        }
        body = json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.URLError as exc:
            raise RuntimeError(f"Translator request failed: {exc}") from exc
        try:
            return str(data["choices"][0]["message"]["content"]).strip()
        except (KeyError, IndexError, TypeError) as exc:
            raise RuntimeError(f"Unexpected translator response: {data!r}") from exc
