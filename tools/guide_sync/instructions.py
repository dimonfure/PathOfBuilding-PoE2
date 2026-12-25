"""Load LLM translation rules and mandatory terms from src/L10n/guide_translation_instructions.txt."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

INSTRUCTIONS_NAME = "guide_translation_instructions.txt"

DEFAULT_SYSTEM_PROMPT = (
    "Ты — профессиональный переводчик гайдов по Path of Exile 2 на русский язык.\n"
    "You are a professional translator of Path of Exile 2 build guides into Russian.\n"
    "1. Translate into natural, fluent Russian prose by full sentences and paragraphs, not word by word.\n"
    "2. Strictly use the official Russian PoE 2 terms from the supplied glossary "
    "(classes, ascendancies, skills, supports, passives, stats, items, currency) exactly as written.\n"
    "3. Ranger = Охотница, Huntress = Копейщица. Never swap them.\n"
    "4. increased / reduced = увеличение / уменьшение; more / less = больше / меньше.\n"
    "5. Preserve all numbers, percentages, +/- signs, ranges, Roman numerals (II, III, IV, V) and abbreviations exactly.\n"
    "6. Never invent, add, drop, merge or reorder sentences. No comments or translator notes.\n"
    "7. Keep every ⟦n⟧…⟦/n⟧ marker pair exactly once around the translation of the same fragment.\n"
    "8. Keep the [1], [2], ... numbering when translating a numbered list.\n"
    "9. Return only the translation."
)

DEFAULT_TERMS: tuple[tuple[str, str], ...] = (
    ("Witch", "Ведьма"),
    ("Warrior", "Воин"),
    ("Ranger", "Охотница"),
    ("Sorceress", "Чародейка"),
    ("Huntress", "Копейщица"),
    ("Mercenary", "Наёмник"),
    ("Monk", "Монах"),
    ("Druid", "Друид"),
)


@dataclass
class Instructions:
    system: str = DEFAULT_SYSTEM_PROMPT
    terms: list[tuple[str, str]] = field(default_factory=lambda: list(DEFAULT_TERMS))
    source: Path | None = None

    @property
    def from_file(self) -> bool:
        return self.source is not None


def instructions_path(root: Path) -> Path:
    return root / "src" / "L10n" / INSTRUCTIONS_NAME


def parse_instructions(text: str) -> tuple[str, list[tuple[str, str]]]:
    """Return the [SYSTEM] prompt and [TERMS] pairs. Lines starting with '#' are comments."""
    section = None
    system_lines: list[str] = []
    terms: list[tuple[str, str]] = []
    for raw in text.replace("\r\n", "\n").split("\n"):
        line = raw.rstrip()
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        header = stripped.upper()
        if header in ("[SYSTEM]", "[TERMS]"):
            section = header[1:-1]
            continue
        if section == "SYSTEM":
            system_lines.append(line)
        elif section == "TERMS" and "=" in stripped:
            en, ru = stripped.split("=", 1)
            en, ru = en.strip(), ru.strip()
            if en and ru:
                terms.append((en, ru))
    return "\n".join(system_lines).strip(), terms


def load_instructions(root: Path | None = None, path: Path | None = None) -> Instructions:
    """Read the bundled instructions; fall back to the built-in copy when missing or empty."""
    target = path or (instructions_path(root) if root is not None else None)
    if target is None or not target.is_file():
        return Instructions()
    try:
        text = target.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return Instructions()
    system, terms = parse_instructions(text)
    if not system:
        return Instructions(terms=terms or list(DEFAULT_TERMS))
    return Instructions(system=system, terms=terms or list(DEFAULT_TERMS), source=target)
