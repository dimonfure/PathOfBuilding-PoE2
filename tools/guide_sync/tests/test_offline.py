"""Offline tests for HTML parsing, cache reuse and write guards."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE))

from adapters import parse_guide  # noqa: E402
from blocks import annotate_terms, llm_text  # noqa: E402
from cache import TranslationCache  # noqa: E402
from detect import is_cloudflare_stub  # noqa: E402
from dictionary import Dictionary  # noqa: E402
from htmlguide import maxroll_structured_html, sanitize_html  # noqa: E402
from pipeline import GuardError, check_guide, sync_guide  # noqa: E402
from pobcode import convert_planner, decode_pob_code, encode_pob_code  # noqa: E402
from source import load_source, read_mhtml  # noqa: E402
from store import load_json  # noqa: E402
from translate import group_batches, looks_untranslated, parse_numbered_batch  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures"
REPO = PACKAGE.parents[1]


def _write_root(tmp: Path) -> Path:
    (tmp / "src" / "L10n").mkdir(parents=True)
    (tmp / "src" / "Data" / "Guides").mkdir(parents=True)
    (tmp / "tools" / "guide_sync").mkdir(parents=True)
    shutil.copy(REPO / "src" / "L10n" / "ru_exact.tsv", tmp / "src" / "L10n" / "ru_exact.tsv")
    shutil.copy(REPO / "src" / "L10n" / "ru_stats.tsv", tmp / "src" / "L10n" / "ru_stats.tsv")
    example = PACKAGE / "config.example.json"
    source_config = example if example.is_file() else PACKAGE / "config.json"
    shutil.copy(source_config, tmp / "tools" / "guide_sync" / "config.json")
    (tmp / "tools" / "guide_sync" / "translation_cache.json").write_text(
        '{"version": 1, "entries": {}}\n', encoding="utf-8"
    )
    (tmp / "tools" / "guide_sync" / "guides.json").write_text(
        json.dumps(
            {
                "guides": [
                    {
                        "id": "sample",
                        "site": "other",
                        "source": str(FIXTURES / "sample_guide.html"),
                        "status": "active",
                        "updated": None,
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    return tmp


class OfflineGuideSyncTests(unittest.TestCase):
    def test_parse_sample_html(self) -> None:
        html = (FIXTURES / "sample_guide.html").read_text(encoding="utf-8")
        parsed = parse_guide(html, "other", "sample_guide.html")
        self.assertEqual(parsed["title"], "Sample Minion Guide")
        self.assertEqual(parsed["updated"], "2026-12-20")
        self.assertTrue(parsed["changelog"])
        self.assertIn("Feeding Frenzy II", parsed["changelog"][0]["text"] + parsed["changelog"][-1]["text"] + "".join(x["text"] for x in parsed["changelog"]))
        self.assertEqual(parsed["pob_url"], "https://pobb.in/demo-build")
        self.assertGreater(parsed["text_length"], 80)

    def test_dictionary_terms_from_tsv(self) -> None:
        dictionary = Dictionary(REPO / "src" / "L10n" / "ru_exact.tsv", REPO / "src" / "L10n" / "ru_stats.tsv")
        terms = dict(dictionary.terms_in("Stack Energy Shield. This is increased and more damage."))
        self.assertEqual(terms["Energy Shield"], "Энергетический щит")
        self.assertEqual(terms["increased"], "увеличение")
        self.assertNotIn("more", terms)
        self.assertNotIn("M", terms)
        self.assertNotIn("s", terms)
        short = dict(dictionary.terms_in("Helm Ascendancy IMG TERM more with from that this have your"))
        self.assertNotIn("M", short)
        self.assertNotIn("S", short)
        self.assertFalse(any(len(key) < 4 for key in short))

    def test_cloudflare_stub(self) -> None:
        html = (FIXTURES / "cloudflare.html").read_text(encoding="utf-8")
        self.assertTrue(is_cloudflare_stub(html))

    def test_mhtml_roundtrip(self) -> None:
        html = (FIXTURES / "sample_guide.html").read_text(encoding="utf-8")
        msg = MIMEMultipart("related")
        msg.attach(MIMEText(html, "html", "utf-8"))
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw) / "sample.mhtml"
            path.write_bytes(msg.as_bytes())
            loaded = read_mhtml(path)
        self.assertIn("Sample Minion Guide", loaded)
        html2, kind, _ = load_source(text="Energy Shield paragraph.\n\nSecond block.")
        self.assertEqual(kind, "text")
        self.assertIn("<p>Energy Shield paragraph.</p>", html2)

    def test_sync_cache_and_check(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = _write_root(Path(raw))
            guide = {
                "id": "sample",
                "site": "other",
                "source": str(FIXTURES / "sample_guide.html"),
                "status": "active",
            }
            first = sync_guide(root, guide, identity=True, progress=lambda *_: None)
            self.assertTrue(first["changed"])
            self.assertGreater(first["translated_blocks"], 0)
            html = (root / "src" / "Data" / "Guides" / "sample" / "guide.html").read_text(encoding="utf-8")
            english = (root / "src" / "Data" / "Guides" / "sample" / "guide_en.html").read_text(encoding="utf-8")
            self.assertIn("l10n-term", html)
            self.assertIn("https://example.test/icon.webp", html)
            self.assertIn("Энергетический щит", html)
            self.assertIn("Energy Shield", english)
            self.assertIn('lang="en"', english)
            meta = load_json(root / "src" / "Data" / "Guides" / "sample" / "meta.json", {})
            self.assertEqual(meta["updated"], "2026-12-20")
            self.assertEqual(meta["pob_url"], "https://pobb.in/demo-build")

            cache = TranslationCache(root / "tools" / "guide_sync" / "translation_cache.json")
            self.assertGreater(len(cache.entries), 0)

            second = sync_guide(root, guide, identity=True, force=True, progress=lambda *_: None)
            self.assertEqual(second["translated_blocks"], 0)
            self.assertGreater(second["cached_blocks"], 0)

            checked = check_guide(root, guide, progress=lambda *_: None)
            self.assertFalse(checked["changed"])

    def test_short_text_guard_writes_bak(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = _write_root(Path(raw))
            guide = {
                "id": "sample",
                "site": "other",
                "source": str(FIXTURES / "sample_guide.html"),
                "status": "active",
            }
            sync_guide(root, guide, identity=True, progress=lambda *_: None)
            short = Path(raw) / "short.html"
            short.write_text(
                "<html><body><article><h1>Sample Minion Guide</h1><p>tiny</p></article></body></html>",
                encoding="utf-8",
            )
            with self.assertRaises(GuardError):
                sync_guide(root, guide, path=str(short), force=True, identity=True, progress=lambda *_: None)
            bak = root / "src" / "Data" / "Guides" / "sample" / "guide.html.bak"
            self.assertTrue(bak.is_file())
            current = (root / "src" / "Data" / "Guides" / "sample" / "guide.html").read_text(encoding="utf-8")
            self.assertIn("Energy Shield", current)

    def test_cloudflare_guard(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = _write_root(Path(raw))
            guide = {
                "id": "sample",
                "site": "other",
                "source": str(FIXTURES / "sample_guide.html"),
                "status": "active",
            }
            sync_guide(root, guide, identity=True, progress=lambda *_: None)
            with self.assertRaises(GuardError):
                sync_guide(
                    root,
                    guide,
                    path=str(FIXTURES / "cloudflare.html"),
                    force=True,
                    identity=True,
                    progress=lambda *_: None,
                )
            self.assertTrue((root / "src" / "Data" / "Guides" / "sample" / "guide.html.bak").is_file())

    def test_no_translate_writes_english_only(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = _write_root(Path(raw))
            guide = {
                "id": "sample",
                "site": "other",
                "source": str(FIXTURES / "sample_guide.html"),
                "status": "active",
            }
            result = sync_guide(root, guide, no_translate=True, progress=lambda *_: None)
            self.assertTrue(result["changed"])
            self.assertEqual(result["translated_blocks"], 0)
            out = root / "src" / "Data" / "Guides" / "sample"
            self.assertTrue((out / "guide_en.html").is_file())
            self.assertFalse((out / "guide.html").is_file())
            self.assertTrue((out / "meta.json").is_file())
            english = (out / "guide_en.html").read_text(encoding="utf-8")
            self.assertIn("Energy Shield", english)
            self.assertNotIn("Энергетический щит", english)
            cache = TranslationCache(root / "tools" / "guide_sync" / "translation_cache.json")
            self.assertEqual(len(cache.entries), 0)

    def test_glossary_does_not_rewrite_inside_words(self) -> None:
        html = annotate_terms("Helm Ascendancy ⟦IMG1⟧ @@TERM0@@ more damage", [("M", "М"), ("S", "Ч"), ("more", "больше"), ("Energy Shield", "Энергетический щит")])
        self.assertIn("Helm", html)
        self.assertIn("Ascendancy", html)
        self.assertNotIn("HelМ", html)
        self.assertNotIn("AЧcendancy", html)
        self.assertNotIn("IМG", html)
        self.assertNotIn("TERМ", html)
        clean = llm_text({"source": "Use ⟦IMG1⟧ Energy Shield with the skill."})
        self.assertNotIn("⟦", clean)
        self.assertNotIn("@@TERM", clean)
        self.assertIn("Energy Shield", clean)

    def test_batching_and_untranslated_guard(self) -> None:
        items = [{"text": "a" * 400}, {"text": "b" * 400}, {"text": "c" * 400}, {"text": "d" * 900}]
        groups = group_batches(items, limit=1800)
        self.assertGreaterEqual(len(groups), 2)
        parsed = parse_numbered_batch("[1] Один\n[2] Два", 2)
        self.assertEqual(parsed, ["Один", "Два"])
        self.assertIsNone(parse_numbered_batch("[1] only one", 2))
        self.assertTrue(looks_untranslated("This English paragraph is still completely untranslated latin text."))
        self.assertFalse(looks_untranslated("Этот абзац уже переведён на русский язык полностью."))

    def test_html_sanitize_and_maxroll_tabs(self) -> None:
        dirty = (
            '<article><button>Get Link</button><button>Follow</button>'
            '<button aria-label="collapse">x</button>'
            '<a href="https://twitter.com/maxroll"> </a>'
            '<p style="position:absolute; transform: rotate(12deg)">Skill rotation</p>'
            '<img src="https://example.test/icon.webp" data-src="https://example.test/icon.webp">'
            "</article>"
        )
        clean = sanitize_html(dirty)
        self.assertNotIn("Get Link", clean)
        self.assertNotIn("Follow", clean)
        self.assertNotIn("position:absolute", clean)
        self.assertIn("Skill rotation", clean)
        post = {
            "title": "Sample Planner Guide Title Long Enough",
            "gutenbergBlock": [
                {
                    "plannerProfile": {
                        "id": "abc123",
                        "data": {
                            "globalNotes": {
                                "intro": {"root": {"type": "root", "children": [{"type": "paragraph", "children": [{"type": "text", "text": "Intro paragraph about Energy Shield stacking for the build."}]}]}},
                                "summary": {"root": {"type": "root", "children": []}},
                            },
                            "profiles": [
                                {"name": "Campaign Crossbow", "widgetNotes": {}, "skills": {}, "skillRotations": []},
                                {"name": "Late", "widgetNotes": {}, "skills": {}, "skillRotations": [{"name": "Clear", "groups": [{"gems": [{"id": "Metadata/Items/Gems/SkillGemPainOffering"}], "text": "Buff"}]}]},
                            ],
                            "noteLists": {
                                "faqs": [{"title": "Why CI?", "text": {"root": {"type": "root", "children": [{"type": "paragraph", "children": [{"type": "text", "text": "Chaos Inoculation keeps you alive."}]}]}}}],
                                "changelog": [{"title": "2026-12-23", "text": {"root": {"type": "root", "children": [{"type": "paragraph", "children": [{"type": "text", "text": "Updated tree."}]}]}}}],
                            },
                        },
                    }
                }
            ],
        }
        html = maxroll_structured_html(post)
        self.assertIsNotNone(html)
        self.assertIn("Campaign Crossbow", html)
        self.assertIn("Late", html)
        self.assertIn('class="tab-btn', html)
        self.assertIn("<details>", html)
        self.assertIn("Why CI?", html)
        self.assertIn("skill-row", html)

    def test_pob_code_encoder(self) -> None:
        xml = (
            '<?xml version="1.0" encoding="UTF-8"?>'
            "<PathOfBuilding2>"
            '<Build level="90" className="Huntress" ascendClassName="Spirit Walker"/>'
            '<Tree activeSpec="1"><Spec title="Late" treeVersion="1_0" classId="8" '
            'ascendClassId="2" classInternalId="8" ascendancyInternalId="Huntress2" '
            'nodes="56651,35234"/></Tree></PathOfBuilding2>'
        )
        code = encode_pob_code(xml)
        self.assertEqual(decode_pob_code(code), xml)
        planner = {
            "class": "Huntress2",
            "data": {
                "profiles": [
                    {
                        "name": "Late",
                        "class": "DexFourb",
                        "ascendancy": "Huntress2",
                        "level": 100,
                        "passives": {
                            "variants": [
                                {
                                    "name": "Late",
                                    "history": [56651, 35234, 6789],
                                    "attributes": {"722": 1, "1140": 0},
                                }
                            ]
                        },
                    }
                ]
            },
        }
        converted = convert_planner(planner, tree_json=REPO / "src" / "TreeData" / "1_0" / "tree.json")
        self.assertTrue(converted)
        decoded = decode_pob_code(converted)
        self.assertIn("<PathOfBuilding2>", decoded)
        self.assertIn('ascendancyInternalId="Huntress2"', decoded)
        self.assertIn("56651,35234,6789", decoded)
        self.assertIn("AttributeOverride", decoded)


if __name__ == "__main__":
    unittest.main()
