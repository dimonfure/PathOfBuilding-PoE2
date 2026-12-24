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
from cache import TranslationCache  # noqa: E402
from detect import is_cloudflare_stub  # noqa: E402
from dictionary import Dictionary  # noqa: E402
from pipeline import GuardError, check_guide, sync_guide  # noqa: E402
from source import load_source, read_mhtml  # noqa: E402
from store import load_json  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures"
REPO = PACKAGE.parents[1]


def _write_root(tmp: Path) -> Path:
    (tmp / "src" / "L10n").mkdir(parents=True)
    (tmp / "src" / "Data" / "Guides").mkdir(parents=True)
    (tmp / "tools" / "guide_sync").mkdir(parents=True)
    shutil.copy(REPO / "src" / "L10n" / "ru_exact.tsv", tmp / "src" / "L10n" / "ru_exact.tsv")
    shutil.copy(REPO / "src" / "L10n" / "ru_stats.tsv", tmp / "src" / "L10n" / "ru_stats.tsv")
    shutil.copy(PACKAGE / "config.json", tmp / "tools" / "guide_sync" / "config.json")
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
        self.assertEqual(terms["more"], "больше")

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


if __name__ == "__main__":
    unittest.main()
