"""Offline tests for HTML parsing, cache reuse and write guards."""

from __future__ import annotations

import io
import json
import shutil
import sys
import tempfile
import threading
import unittest
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE))

from adapters import parse_guide  # noqa: E402
from blocks import annotate_terms, llm_text  # noqa: E402
from cache import TranslationCache  # noqa: E402
from cli import _force_utf8, main as cli_main  # noqa: E402
import cli as cli_module  # noqa: E402
from detect import is_cloudflare_stub  # noqa: E402
from dictionary import Dictionary  # noqa: E402
from htmlguide import maxroll_structured_html, sanitize_html  # noqa: E402
from pack import export_guide, import_guide  # noqa: E402
from paths import set_data_dir  # noqa: E402
from pipeline import GuardError, check_guide, sync_guide  # noqa: E402
from pobcode import convert_planner, decode_pob_code, encode_pob_code  # noqa: E402
from render import write_guide_html  # noqa: E402
from source import load_source, read_mhtml, text_to_html  # noqa: E402
from store import load_json, save_guides  # noqa: E402
from translate import Translator, group_batches, looks_untranslated, parse_numbered_batch  # noqa: E402
import pipeline  # noqa: E402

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
    def setUp(self) -> None:
        self._progress_tmp = tempfile.TemporaryDirectory()
        progress_file = Path(self._progress_tmp.name) / ".progress.txt"
        self._old_progress = pipeline.progress_path
        pipeline.progress_path = lambda: progress_file

    def tearDown(self) -> None:
        pipeline.progress_path = self._old_progress
        set_data_dir(None)
        self._progress_tmp.cleanup()

    def test_parse_sample_html(self) -> None:
        html = (FIXTURES / "sample_guide.html").read_text(encoding="utf-8")
        parsed = parse_guide(html, "other", "sample_guide.html")
        self.assertEqual(parsed["title"], "Sample Minion Guide")
        self.assertEqual(parsed["updated"], "2026-12-20")
        self.assertTrue(parsed["changelog"])
        self.assertIn("Feeding Frenzy II", parsed["changelog"][0]["text"] + parsed["changelog"][-1]["text"] + "".join(x["text"] for x in parsed["changelog"]))
        self.assertEqual(parsed["pob_url"], "https://pobb.in/demo-build")
        self.assertGreater(parsed["text_length"], 80)

    def test_maxroll_html_without_embedded_state(self) -> None:
        html = (FIXTURES / "maxroll_html_guide.html").read_text(encoding="utf-8")
        self.assertNotIn("__NEXT_DATA__", html)
        self.assertNotIn("__remixContext", html)
        self.assertNotIn("maxroll.gg/poe2/planner/cm547b06", html)
        parsed = parse_guide(html, "maxroll", "https://maxroll.gg/poe2/build-guides/minion-army-spirit-walker-build-guide")
        self.assertEqual(parsed["title"], "Minion Army Spirit Walker Build Guide")
        self.assertGreater(parsed["text_length"], 200)
        self.assertIn("Wild Protector", parsed["plain"])
        self.assertIn("Sceptre with minion damage", parsed["plain"])
        self.assertNotIn("NAVIGATION_CHROME_SHOULD_NOT_APPEAR", parsed["plain"])
        self.assertNotIn("FOOTER_CHROME_SHOULD_NOT_APPEAR", parsed["plain"])
        self.assertEqual(parsed["planner_url"], "https://maxroll.gg/poe2/planner/cm547b06")
        self.assertNotEqual(parsed["planner_url"], "https://maxroll.gg/poe2/planner/featured-other-build")
        self.assertGreaterEqual(len(parsed["changelog"]), 2)
        self.assertEqual(parsed["changelog"][0]["date"], "December 25, 2026")
        self.assertIn("bloodmark sceptre", parsed["changelog"][0]["text"])
        self.assertIn("Feeding Frenzy II", parsed["changelog"][1]["text"])

    def test_maxroll_remix_structured_path(self) -> None:
        html = (FIXTURES / "maxroll_html_guide.html").read_text(encoding="utf-8")
        post = {
            "title": "Remix Minion Army Guide",
            "modifiedIso": "2026-12-25T16:15:32+00:00",
            "gutenbergBlock": [
                {
                    "plannerProfile": {
                        "id": "cm547b06",
                        "data": {
                            "globalNotes": {
                                "intro": {
                                    "root": {
                                        "type": "root",
                                        "children": [
                                            {
                                                "type": "paragraph",
                                                "children": [
                                                    {
                                                        "type": "text",
                                                        "text": "Structured remix notes keep the Spirit Walker minion army plan readable.",
                                                    }
                                                ],
                                            }
                                        ],
                                    }
                                },
                                "summary": {"root": {"type": "root", "children": []}},
                            },
                            "profiles": [
                                {"name": "Campaign Minions", "widgetNotes": {}, "skills": {}, "skillRotations": []}
                            ],
                            "noteLists": {
                                "faqs": [],
                                "changelog": [
                                    {
                                        "title": "2026-12-25",
                                        "text": {
                                            "root": {
                                                "type": "root",
                                                "children": [
                                                    {
                                                        "type": "paragraph",
                                                        "children": [{"type": "text", "text": "Updated tree."}],
                                                    }
                                                ],
                                            }
                                        },
                                    }
                                ],
                            },
                        },
                    }
                }
            ],
        }
        remix = (
            "<script>window.__remixContext = "
            + json.dumps({"state": {"loaderData": {"branch-posts": {"post": post}}}})
            + ";</script>"
        )
        parsed = parse_guide(html.replace("</body>", remix + "</body>"), "maxroll", "https://maxroll.gg/x")
        self.assertEqual(parsed["title"], "Remix Minion Army Guide")
        self.assertIn("Build variants", parsed["plain"])
        self.assertIn("Campaign Minions", parsed["plain"])
        self.assertEqual(parsed["planner_url"], "https://maxroll.gg/poe2/planner/cm547b06")
        self.assertEqual(parsed["changelog"][0]["text"], "Updated tree.")
        self.assertGreater(parsed["text_length"], 80)

    def test_html_fallback_skips_empty_article(self) -> None:
        html = """<!DOCTYPE html><html><body>
        <nav>Site menu that is long enough to look like chrome around a guide page.</nav>
        <article></article>
        <main>
          <h1>Fallback Guide Title</h1>
          <p>The real guide text lives outside the empty article tag and must still be extracted for translation.</p>
          <ul><li>Keep minion life high during mapping encounters in the endgame.</li></ul>
        </main>
        <footer>Footer legal links and newsletter signup text that should stay out of the guide body.</footer>
        </body></html>"""
        parsed = parse_guide(html, "other", "fallback.html")
        self.assertGreater(parsed["text_length"], 80)
        self.assertIn("real guide text", parsed["plain"])
        self.assertNotIn("newsletter signup", parsed["plain"])

    def test_empty_shell_is_rejected(self) -> None:
        html = "<html><head><title>Maxroll</title></head><body><nav>Path of Exile 2 Diablo IV Last Epoch</nav></body></html>"
        parsed = parse_guide(html, "maxroll", "https://maxroll.gg/x")
        self.assertEqual(parsed["text_length"], 0)
        with tempfile.TemporaryDirectory() as raw:
            root = _write_root(Path(raw))
            guide = {
                "id": "sample",
                "site": "maxroll",
                "source": str(FIXTURES / "maxroll_html_guide.html"),
                "status": "active",
            }
            empty = Path(raw) / "empty.html"
            empty.write_text(html, encoding="utf-8")
            with self.assertRaises(GuardError):
                check_guide(root, guide, path=str(empty), progress=lambda *_: None)
            with self.assertRaises(GuardError):
                sync_guide(root, guide, path=str(empty), identity=True, progress=lambda *_: None)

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

            second = sync_guide(root, guide, identity=True, progress=lambda *_: None)
            self.assertEqual(second["translated_blocks"], 0)
            self.assertTrue(second.get("skipped_translation") or second["cached_blocks"] > 0)

            forced = sync_guide(root, guide, identity=True, force=True, progress=lambda *_: None)
            self.assertGreater(forced["translated_blocks"], 0)
            self.assertEqual(forced["cached_blocks"], 0)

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


def _cli(root: Path, data: Path, *args: str) -> tuple[int, dict, str]:
    stdout = io.StringIO()
    stderr = io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        code = cli_main(["--root", str(root), "--data-dir", str(data), *args])
    text = stdout.getvalue()
    payload = {}
    for line in reversed(text.splitlines()):
        stripped = line.strip()
        if stripped.startswith("{") and stripped.endswith("}"):
            payload = json.loads(stripped)
            break
    return code, payload, text + stderr.getvalue()


class _TranslatorHandler(BaseHTTPRequestHandler):
    mode = "ok"
    calls = 0
    fail_after = 1

    def log_message(self, format: str, *args) -> None:  # noqa: A003
        return

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        raw_req = self.rfile.read(length)
        type(self).calls += 1
        if self.mode == "timeout":
            threading.Event().wait(2)
            return
        if self.mode == "http":
            self.send_error(503, "unavailable")
            return
        if self.mode == "nonjson":
            body = b"not-json"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        if self.mode == "fail_second" and self.calls > self.fail_after:
            self.send_error(500, "later batch failed")
            return
        prompt = ""
        try:
            prompt = json.loads(raw_req.decode("utf-8"))["messages"][-1]["content"]
        except (json.JSONDecodeError, KeyError, IndexError, TypeError, UnicodeDecodeError):
            prompt = ""
        numbered = []
        for line in prompt.splitlines():
            if line.startswith("[") and "]" in line:
                numbered.append(line.split("]", 1)[0] + "] Переведённый блок про энергетический щит.")
        content = "\n".join(numbered) if numbered else "Переведённый блок про энергетический щит."
        payload = {
            "choices": [{"message": {"content": content}}]
        }
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


class GuideSyncReviewFixesTests(unittest.TestCase):
    def setUp(self) -> None:
        self._progress_tmp = tempfile.TemporaryDirectory()
        progress_file = Path(self._progress_tmp.name) / ".progress.txt"
        self._old_progress = pipeline.progress_path
        pipeline.progress_path = lambda: progress_file
        self._work = tempfile.TemporaryDirectory()
        self.root = _write_root(Path(self._work.name) / "repo")
        self.data = Path(self._work.name) / "data"
        self.data.mkdir()
        set_data_dir(self.data)
        save_guides(
            self.data / "guides.json",
            [
                {
                    "id": "sample",
                    "site": "other",
                    "source": str(FIXTURES / "sample_guide.html"),
                    "status": "active",
                    "updated": None,
                }
            ],
        )
        (self.data / "config.json").write_text(
            (PACKAGE / "config.example.json").read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        (self.data / "translation_cache.json").write_text(
            '{"version": 1, "entries": {}}\n', encoding="utf-8"
        )

    def tearDown(self) -> None:
        pipeline.progress_path = self._old_progress
        set_data_dir(None)
        self._progress_tmp.cleanup()
        self._work.cleanup()
        self.assertFalse((PACKAGE / ".progress.txt").exists())

    def test_m4_sanitizes_handlers_uris_and_dangerous_tags(self) -> None:
        dirty = (
            '<article><img src="https://example.test/x.png" onerror="alert(1)">'
            '<a href="javascript:alert(1)">bad</a>'
            '<a href="vbscript:msgbox(1)">vb</a>'
            '<a href="data:text/html;base64,PHNjcmlwdD4=">data</a>'
            '<p onclick="steal()" onmouseover="x()">Skill</p>'
            '<form action="https://evil.test"><input name="q"></form>'
            "<object data='x'></object><embed src='x'>"
            '<meta http-equiv="refresh" content="0;url=https://evil.test">'
            '<base href="https://evil.test/">'
            '<link rel="import" href="https://evil.test/x.html">'
            "<script>alert(1)</script>"
            '<iframe src="https://evil.test"></iframe>'
            "<p>Safe paragraph</p></article>"
        )
        clean = sanitize_html(dirty)
        lowered = clean.lower()
        self.assertNotIn("onerror", lowered)
        self.assertNotIn("onclick", lowered)
        self.assertNotIn("onmouseover", lowered)
        self.assertNotIn("javascript:", lowered)
        self.assertNotIn("vbscript:", lowered)
        self.assertNotIn("<script", lowered)
        self.assertNotIn("<iframe", lowered)
        self.assertNotIn("<object", lowered)
        self.assertNotIn("<embed", lowered)
        self.assertNotIn("<form", lowered)
        self.assertNotIn("<input", lowered)
        self.assertNotIn("http-equiv", lowered)
        self.assertNotIn("<base", lowered)
        self.assertNotIn('rel="import"', lowered)
        self.assertIn("Safe paragraph", clean)

        page = Path(self._work.name) / "dirty.html"
        page.write_text(
            "<html><body><article><h1>Dirty Guide Title</h1>"
            "<p>Energy Shield paragraph that is long enough to keep as a guide body.</p>"
            '<img src="https://example.test/icon.webp" onerror="alert(1)">'
            '<a href="javascript:alert(1)">click</a>'
            "</article></body></html>",
            encoding="utf-8",
        )
        guide = {"id": "dirty", "site": "other", "source": str(page), "status": "active"}
        sync_guide(self.root, guide, identity=True, progress=lambda *_: None)
        html = (self.data / "guides" / "dirty" / "guide.html").read_text(encoding="utf-8")
        self.assertNotIn("onerror", html.lower())
        self.assertNotIn("javascript:", html.lower())
        self.assertIn('querySelectorAll(".tab-btn")', html)

        imported = Path(self._work.name) / "evil.pobguide"
        with zipfile.ZipFile(imported, "w") as zf:
            zf.writestr(
                "guide.html",
                '<html><body><p onclick="x()">Imported</p>'
                '<script>alert(1)</script>'
                '<script>(function () { var buttons = document.querySelectorAll(".tab-btn");'
                ' buttons.forEach(function (btn) { btn.addEventListener("click", function () {}); }); })();</script>'
                "</body></html>",
            )
        import_guide(self.root, "imported", imported)
        imported_html = (self.data / "guides" / "imported" / "guide.html").read_text(encoding="utf-8")
        self.assertNotIn("onclick", imported_html.lower())
        self.assertNotIn("alert(1)", imported_html)
        self.assertIn('querySelectorAll(".tab-btn")', imported_html)

    def test_m5_merge_preserves_concurrent_rename_pause_delete(self) -> None:
        save_guides(
            self.data / "guides.json",
            [
                {"id": "keep", "site": "other", "source": "a", "status": "active", "title": "Old"},
                {"id": "pause-me", "site": "other", "source": "b", "status": "active"},
                {"id": "gone", "site": "other", "source": "c", "status": "active"},
            ],
        )
        original_sync = cli_module.sync_guide

        def fake_sync(root, guide, **kwargs):
            latest = json.loads((self.data / "guides.json").read_text(encoding="utf-8"))
            rewritten = []
            for item in latest["guides"]:
                if item["id"] == "keep":
                    item["title"] = "Renamed during sync"
                elif item["id"] == "pause-me":
                    item["status"] = "paused"
                elif item["id"] == "gone":
                    continue
                rewritten.append(item)
            save_guides(self.data / "guides.json", rewritten)
            return {
                "ok": True,
                "id": guide["id"],
                "updated": "2026-12-25",
                "what_changed": "notes",
                "pob_url": "https://pobb.in/x",
                "pob_code": "abc",
                "planner_url": None,
                "etag": "etag-1",
                "last_modified": "Wed, 01 Jan 2026 00:00:00 GMT",
                "content_hash": "hash",
                "last_sync": "2026-12-25T00:00:00Z",
            }

        cli_module.sync_guide = fake_sync  # type: ignore[assignment]
        try:
            code, payload, log = _cli(self.root, self.data, "sync", "--id", "keep", "--identity")
        finally:
            cli_module.sync_guide = original_sync  # type: ignore[assignment]
        self.assertEqual(code, 0, log)
        self.assertTrue(payload.get("ok"))
        saved = load_json(self.data / "guides.json", {})
        by_id = {item["id"]: item for item in saved["guides"]}
        self.assertEqual(by_id["keep"]["title"], "Renamed during sync")
        self.assertEqual(by_id["keep"]["updated"], "2026-12-25")
        self.assertEqual(by_id["pause-me"]["status"], "paused")
        self.assertNotIn("gone", by_id)

    def test_m6_translator_errors_are_json_and_cache_is_kept(self) -> None:
        server = ThreadingHTTPServer(("127.0.0.1", 0), _TranslatorHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            host, port = server.server_address[:2]
            (self.data / "config.json").write_text(
                json.dumps(
                    {
                        "base_url": f"http://{host}:{port}/v1",
                        "model": "test",
                        "api_key": "",
                        "timeout": 1,
                        "temperature": 0,
                    }
                ),
                encoding="utf-8",
            )
            page = Path(self._work.name) / "long.html"
            paragraphs = "".join(
                f"<p>{'Energy Shield stacking and minion damage for the guide body. ' * 18}Paragraph {i}.</p>"
                for i in range(6)
            )
            page.write_text(
                f"<html><body><article><h1>Cache Guide</h1>{paragraphs}</article></body></html>",
                encoding="utf-8",
            )
            save_guides(
                self.data / "guides.json",
                [{"id": "cache", "site": "other", "source": str(page), "status": "active"}],
            )
            _TranslatorHandler.mode = "fail_second"
            _TranslatorHandler.calls = 0
            _TranslatorHandler.fail_after = 1
            code, payload, log = _cli(self.root, self.data, "sync", "--id", "cache")
            self.assertNotEqual(code, 0)
            self.assertFalse(payload.get("ok"))
            self.assertNotIn("Traceback", log)
            cache = TranslationCache(self.data / "translation_cache.json")
            self.assertGreater(len(cache.entries), 0)

            for mode in ("timeout", "http", "nonjson"):
                _TranslatorHandler.mode = mode
                _TranslatorHandler.calls = 0
                code, payload, log = _cli(self.root, self.data, "sync", "--id", "cache", "--force")
                self.assertNotEqual(code, 0, mode)
                self.assertEqual(payload.get("ok"), False, mode)
                self.assertTrue(payload.get("error") or payload.get("results"), mode)
                self.assertNotIn("Traceback", log)
        finally:
            server.shutdown()
            server.server_close()

    def test_m7_hash_change_updates_without_date_or_changelog(self) -> None:
        page = Path(self._work.name) / "nodate.html"
        page.write_text(
            "<html><body><article><h1>No Date Guide</h1>"
            "<p>First version of a guide paragraph about Energy Shield.</p>"
            "</article></body></html>",
            encoding="utf-8",
        )
        guide = {"id": "nodate", "site": "other", "source": str(page), "status": "active"}
        first = sync_guide(self.root, guide, identity=True, progress=lambda *_: None)
        self.assertTrue(first["changed"])
        html = (self.data / "guides" / "nodate" / "guide.html").read_text(encoding="utf-8")
        self.assertIn("First version", html)
        page.write_text(
            "<html><body><article><h1>No Date Guide</h1>"
            "<p>Second version of a guide paragraph about Energy Shield.</p>"
            "</article></body></html>",
            encoding="utf-8",
        )
        second = sync_guide(self.root, guide, identity=True, progress=lambda *_: None)
        self.assertTrue(second["changed"])
        updated = (self.data / "guides" / "nodate" / "guide.html").read_text(encoding="utf-8")
        self.assertIn("Second version", updated)
        self.assertNotIn("First version", updated)

    def test_m8_pasted_text_keeps_paragraphs_and_unique_source(self) -> None:
        shared = self.data / ".paste.txt"
        shared.write_text("Minion starter title\n\nFirst paragraph.\nStill first.\n\nSecond paragraph.", encoding="utf-8")
        code, payload, log = _cli(self.root, self.data, "add", "--id", "paste-a", "--file", str(shared))
        self.assertEqual(code, 0, log)
        stored = self.data / "guides" / "paste-a" / "source.txt"
        self.assertTrue(stored.is_file())
        self.assertEqual(Path(payload.get("source")).resolve(), stored.resolve())
        shared.write_text("Other guide title\n\nDifferent body.", encoding="utf-8")
        code, payload, log = _cli(self.root, self.data, "add", "--id", "paste-b", "--file", str(shared))
        self.assertEqual(code, 0, log)
        self.assertTrue((self.data / "guides" / "paste-b" / "source.txt").is_file())
        self.assertIn("Minion starter title", stored.read_text(encoding="utf-8"))
        code, payload, log = _cli(
            self.root, self.data, "sync", "--id", "paste-a", "--file", str(shared), "--identity"
        )
        self.assertEqual(code, 0, log)
        html = (self.data / "guides" / "paste-a" / "guide.html").read_text(encoding="utf-8")
        self.assertIn("Minion starter title", html)
        self.assertIn("First paragraph.", html)
        self.assertIn("<br>", html)
        self.assertIn("Second paragraph.", html)
        self.assertNotIn("Untitled guide", html)
        rendered = text_to_html("Title line\n\nPara one.\nline two.\n\nPara two.", title="Title line")
        self.assertIn("<p>Para one.<br>line two.</p>", rendered)
        self.assertIn("<h1>Title line</h1>", rendered)

    def test_m7_cli_remove_deletes_guide_dir_and_assets(self) -> None:
        guide = {
            "id": "sample",
            "site": "other",
            "source": str(FIXTURES / "sample_guide.html"),
            "status": "active",
        }
        sync_guide(self.root, guide, identity=True, progress=lambda *_: None)
        assets = self.data / "guides" / "sample" / "assets"
        assets.mkdir(parents=True, exist_ok=True)
        (assets / "icon.webp").write_bytes(b"img")
        code, payload, log = _cli(self.root, self.data, "remove", "--id", "sample")
        self.assertEqual(code, 0, log)
        self.assertTrue(payload.get("ok"))
        self.assertFalse((self.data / "guides" / "sample").exists())

    def test_m8_export_import_assets_backup_and_clean_errors(self) -> None:
        guide = {
            "id": "sample",
            "site": "other",
            "source": str(FIXTURES / "sample_guide.html"),
            "status": "active",
        }
        sync_guide(self.root, guide, identity=True, progress=lambda *_: None)
        assets = self.data / "guides" / "sample" / "assets"
        assets.mkdir(parents=True, exist_ok=True)
        (assets / "icon.webp").write_bytes(b"webp-bytes")
        archive = Path(self._work.name) / "sample.pobguide"
        code, payload, log = _cli(self.root, self.data, "export", "--id", "sample", "--out", str(archive))
        self.assertEqual(code, 0, log)
        with zipfile.ZipFile(archive) as zf:
            names = zf.namelist()
        self.assertIn("guide.html", names)
        self.assertTrue(any(name.startswith("assets/") for name in names))

        previous = (self.data / "guides" / "sample" / "guide.html").read_text(encoding="utf-8")
        code, payload, log = _cli(self.root, self.data, "import", "--id", "sample", "--src", str(archive))
        self.assertEqual(code, 0, log)
        self.assertTrue((self.data / "guides" / "sample" / "guide.html.bak").is_file())
        self.assertEqual(
            (self.data / "guides" / "sample" / "guide.html.bak").read_text(encoding="utf-8"),
            previous,
        )
        self.assertTrue((self.data / "guides" / "sample" / "assets" / "icon.webp").is_file())

        bad = Path(self._work.name) / "broken.pobguide"
        bad.write_bytes(b"not-a-zip")
        code, payload, log = _cli(self.root, self.data, "import", "--id", "sample", "--src", str(bad))
        self.assertNotEqual(code, 0)
        self.assertEqual(payload.get("ok"), False)
        self.assertIn("error", payload)
        self.assertNotIn("Traceback", log)

        code, payload, log = _cli(self.root, self.data, "export", "--id", "missing-id", "--out", str(archive))
        self.assertNotEqual(code, 0)
        self.assertEqual(payload.get("ok"), False)
        self.assertNotIn("Traceback", log)

    def test_m17_sync_file_requires_id(self) -> None:
        page = Path(self._work.name) / "one.html"
        page.write_text("<html><body><article><h1>One</h1><p>Body text for the guide.</p></article></body></html>", encoding="utf-8")
        code, payload, log = _cli(self.root, self.data, "sync", "--file", str(page), "--identity")
        self.assertNotEqual(code, 0)
        self.assertEqual(payload.get("ok"), False)
        self.assertIn("--id", payload.get("error", "") + log)
        self.assertNotIn("Traceback", log)

    def test_m18_zero_temperature_and_timeout_are_kept(self) -> None:
        translator = Translator({"timeout": 0, "temperature": 0})
        self.assertEqual(translator.timeout, 0)
        self.assertEqual(translator.temperature, 0.0)
        missing = Translator({})
        self.assertEqual(missing.timeout, 120)
        self.assertEqual(missing.temperature, 0.2)

    def test_p1_cli_forces_utf8_stdio(self) -> None:
        _force_utf8()
        self.assertEqual((sys.stdout.encoding or "").lower().replace("_", "-"), "utf-8")
        self.assertEqual((sys.stderr.encoding or "").lower().replace("_", "-"), "utf-8")
        code, payload, log = _cli(self.root, self.data, "check", "--id", "sample")
        self.assertIn(code, (0, 1), log)

    def test_update_without_translate_marks_stale_and_force_translates(self) -> None:
        source = Path(self._work.name) / "mutable_guide.html"
        original = (FIXTURES / "sample_guide.html").read_text(encoding="utf-8")
        source.write_text(original, encoding="utf-8")
        save_guides(
            self.data / "guides.json",
            [{"id": "sample", "site": "other", "source": str(source), "status": "active"}],
        )
        code, payload, log = _cli(self.root, self.data, "sync", "--id", "sample", "--identity")
        self.assertEqual(code, 0, log)
        translations_path = self.data / "guides" / "sample" / "translations.json"
        html_path = self.data / "guides" / "sample" / "guide.html"
        kept = translations_path.read_text(encoding="utf-8") if translations_path.is_file() else html_path.read_text(encoding="utf-8")
        source.write_text(original.replace("</article>", "<p>Новый абзац после правки.</p></article>"), encoding="utf-8")
        code, payload, log = _cli(self.root, self.data, "--no-translate", "sync", "--id", "sample")
        self.assertEqual(code, 0, log)
        result = (payload.get("results") or [payload])[0]
        self.assertTrue(result.get("changed"))
        self.assertEqual(result.get("translated_blocks"), 0)
        meta = json.loads((self.data / "guides" / "sample" / "meta.json").read_text(encoding="utf-8"))
        self.assertTrue(meta.get("translation_stale"))
        if translations_path.is_file():
            self.assertEqual(translations_path.read_text(encoding="utf-8"), kept)
        else:
            self.assertEqual(html_path.read_text(encoding="utf-8"), kept)
        code, payload, log = _cli(self.root, self.data, "sync", "--id", "sample", "--identity")
        self.assertEqual(code, 0, log)
        refreshed = (payload.get("results") or [payload])[0]
        self.assertTrue(refreshed.get("changed") or (refreshed.get("translated_blocks") or 0) > 0 or refreshed.get("cached_blocks") is not None)
        code, payload, log = _cli(self.root, self.data, "sync", "--id", "sample", "--force", "--identity")
        self.assertEqual(code, 0, log)
        meta = json.loads((self.data / "guides" / "sample" / "meta.json").read_text(encoding="utf-8"))
        self.assertFalse(meta.get("translation_stale"))
        self.assertEqual(meta.get("translated_source_hash"), meta.get("source_hash"))

    def test_remove_deletes_export_json_rebuilds_extension_and_keeps_cache(self) -> None:
        data = Path(self._work.name) / "Документы" / "Path of Building (PoE2)" / "Guides"
        data.mkdir(parents=True)
        set_data_dir(data)
        save_guides(
            data / "guides.json",
            [{"id": "sample", "site": "other", "source": str(FIXTURES / "sample_guide.html"), "status": "active"}],
        )
        (data / "translation_cache.json").write_text('{"version": 1, "entries": {"keep": true}}\n', encoding="utf-8")
        code, payload, log = _cli(self.root, data, "sync", "--id", "sample", "--identity")
        self.assertEqual(code, 0, log)
        (data / "sample.json").write_text('{"id":"sample"}\n', encoding="utf-8")
        (data / ".paste-sample.paste.txt").write_text("paste", encoding="utf-8")
        code, payload, log = _cli(self.root, data, "rebuild-extension")
        self.assertEqual(code, 0, log)
        code, payload, log = _cli(self.root, data, "remove", "--id", "sample")
        self.assertEqual(code, 0, log)
        self.assertTrue(payload.get("ok"))
        self.assertFalse((data / "guides" / "sample").exists())
        self.assertFalse((data / "sample.json").exists())
        self.assertTrue((data / "translation_cache.json").is_file())
        self.assertIn("keep", (data / "translation_cache.json").read_text(encoding="utf-8"))
        translations = data / "browser_extension" / "translations_data.json"
        self.assertTrue(translations.is_file())
        overlay = json.loads(translations.read_text(encoding="utf-8"))
        self.assertEqual(overlay.get("entries") or {}, {})

    def test_render_keeps_builtin_tab_script(self) -> None:
        dest = Path(self._work.name) / "guide.html"
        write_guide_html(
            dest,
            title="Tabs",
            site="other",
            updated=None,
            what_changed="",
            pob_url=None,
            pob_code=None,
            content_html='<section class="guide-tabs"><button class="tab-btn" data-tab="a">A</button></section>',
        )
        html = dest.read_text(encoding="utf-8")
        self.assertIn('querySelectorAll(".tab-btn")', html)


if __name__ == "__main__":
    unittest.main()

