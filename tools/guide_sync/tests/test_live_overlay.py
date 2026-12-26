"""Tests for live web guides: bundled instructions, overlay payload, VRAM unload, launch."""

from __future__ import annotations

import io
import json
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

PACKAGE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PACKAGE))

import cli as cli_module  # noqa: E402
import launcher  # noqa: E402
import ollama  # noqa: E402
import paths  # noqa: E402
import pipeline  # noqa: E402
from dictionary import Dictionary  # noqa: E402
from extension import GLOSSARY_JS, TRANSLATIONS_JS, TRANSLATIONS_JSON, build_extension, build_glossary  # noqa: E402
from glossary import apply_stat_template, compile_stat_templates, lookup_stat, stat_key  # noqa: E402
from instructions import DEFAULT_SYSTEM_PROMPT, load_instructions, parse_instructions  # noqa: E402
from ollama import OllamaSession, api_root  # noqa: E402
from overlay import extract_segments, load_translations, overlay_entries, save_translations  # noqa: E402
from pack import export_guide, import_guide  # noqa: E402
from paths import set_data_dir  # noqa: E402
from store import save_guides  # noqa: E402
from translate import Translator, fix_markers  # noqa: E402

REPO = PACKAGE.parents[1]
L10N = REPO / "src" / "L10n"

LEXICAL_PAGE = """<!DOCTYPE html><html><head><title>Ice Strike Monk</title></head><body>
<nav><a href="/">Home</a></nav>
<article>
<h1>Ice Strike Monk Build Guide</h1>
<p><span>This build uses </span><span class="poe2-active-skill" data-poe2-id="Fireball">Fireball</span><span> to clear packs quickly.</span></p>
<ul><li><span>Huntress</span></li><li>Stack <a href="/es">Energy Shield</a> on every slot.</li></ul>
</article>
<script>window.__remixContext = {"state":{"loaderData":{
 "root":{"siteMenu":[{"name":"Main Menu Entry For The Site"}]},
 "branch-posts":{"hotTopics":[{"title":"Another article that must not be translated"}],
  "post":{"title":"Ice Strike Monk Build Guide","gutenbergBlock":[{"plannerProfile":{"data":{
   "profiles":[{"name":"League Starter","widgetNotes":{"skills":{"root":{"type":"root","children":[
    {"type":"paragraph","children":[
      {"type":"text","text":"Swap to ","format":0},
      {"type":"embed","text":"Ice Strike"},
      {"type":"text","text":" once you reach level twelve.","format":0}]}]}}}}],
   "noteLists":{"faqs":[{"title":"Why do I run out of mana so fast?","text":{"root":{"type":"root","children":[
    {"type":"paragraph","children":[{"type":"text","text":"Use a mana flask and level your mana leech support.","format":0}]}]}}}]}
  }}}]}}}}};</script>
</body></html>"""


def _write_root(tmp: Path) -> Path:
    (tmp / "src" / "L10n").mkdir(parents=True)
    (tmp / "src" / "Data" / "Guides").mkdir(parents=True)
    (tmp / "tools" / "guide_sync").mkdir(parents=True)
    for name in ("ru_exact.tsv", "ru_stats.tsv", "guide_translation_instructions.txt"):
        shutil.copy(L10N / name, tmp / "src" / "L10n" / name)
    return tmp


def _cli(root: Path, data: Path, *args: str) -> tuple[int, dict, str]:
    stdout, stderr = io.StringIO(), io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        code = cli_module.main(["--root", str(root), "--data-dir", str(data), *args])
    text = stdout.getvalue()
    payload: dict = {}
    for line in reversed(text.splitlines()):
        stripped = line.strip()
        if stripped.startswith("{") and stripped.endswith("}"):
            payload = json.loads(stripped)
            break
    return code, payload, text + stderr.getvalue()


def _js_payload(path: Path, name: str) -> dict:
    text = path.read_text(encoding="utf-8")
    prefix = f"globalThis.{name} = "
    assert text.startswith(prefix), text[:80]
    return json.loads(text[len(prefix):].rstrip().rstrip(";"))


class _FakeOllama(BaseHTTPRequestHandler):
    """Serves the guide page, OpenAI chat completions and Ollama /api/* calls."""

    requests: list[tuple[str, dict]] = []
    page = LEXICAL_PAGE
    fail_chat = False

    def log_message(self, format: str, *args) -> None:  # noqa: A003
        return

    def _send(self, code: int, body: bytes, ctype: str = "application/json") -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        type(self).requests.append(("GET " + self.path, {}))
        if self.path == "/api/tags":
            self._send(200, b'{"models":[]}')
        else:
            self._send(200, type(self).page.encode("utf-8"), "text/html; charset=utf-8")

    def do_POST(self) -> None:  # noqa: N802
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        body = json.loads(raw.decode("utf-8") or "{}")
        type(self).requests.append(("POST " + self.path, body))
        if self.path.endswith("/api/generate"):
            self._send(200, json.dumps({"done": True, "done_reason": "unload"}).encode())
            return
        if type(self).fail_chat:
            self.send_error(500, "model crashed")
            return
        prompt = body["messages"][-1]["content"]
        text = prompt.split("\nText:\n", 1)[-1]
        lines = []
        for line in text.splitlines():
            if line.startswith("[") and "]" in line:
                num, rest = line.split("]", 1)
                lines.append(num + "] RU:" + rest.strip())
        content = "\n".join(lines) if lines else "RU:" + text.strip()
        self._send(200, json.dumps({"choices": [{"message": {"content": content}}]}).encode())


class LiveOverlayTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name)
        self.root = _write_root(tmp / "repo")
        self.data = tmp / "data"
        self.data.mkdir()
        self._old_progress = pipeline.progress_path
        pipeline.progress_path = lambda: tmp / ".progress.txt"
        _FakeOllama.requests = []
        _FakeOllama.fail_chat = False
        _FakeOllama.page = LEXICAL_PAGE

    def tearDown(self) -> None:
        pipeline.progress_path = self._old_progress
        set_data_dir(None)
        self._tmp.cleanup()

    def _server(self) -> tuple[ThreadingHTTPServer, str]:
        server = ThreadingHTTPServer(("127.0.0.1", 0), _FakeOllama)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        host, port = server.server_address[:2]
        return server, f"http://{host}:{port}"

    def _config(self, base: str, timeout: int = 5) -> None:
        (self.data / "config.json").write_text(
            json.dumps({"base_url": base + "/v1", "model": "translategemma:12b-8k", "timeout": timeout, "temperature": 0}),
            encoding="utf-8",
        )

    # ------------------------------------------------------------ instructions

    def test_bundled_instructions_are_loaded(self) -> None:
        loaded = load_instructions(REPO)
        self.assertTrue(loaded.from_file)
        self.assertIn("Ranger = Охотница", loaded.system)
        self.assertIn("Huntress = Копейщица", loaded.system)
        self.assertIn("⟦1⟧", loaded.system)
        self.assertNotIn("Строки, начинающиеся с '#'", loaded.system, "comments must not reach the model")
        terms = dict(loaded.terms)
        self.assertEqual(terms["Ranger"], "Охотница")
        self.assertEqual(terms["Huntress"], "Копейщица")

    def test_instructions_fallback_and_parsing(self) -> None:
        missing = load_instructions(path=Path(self._tmp.name) / "nope.txt")
        self.assertFalse(missing.from_file)
        self.assertEqual(missing.system, DEFAULT_SYSTEM_PROMPT)
        self.assertIn(("Huntress", "Копейщица"), missing.terms)
        system, terms = parse_instructions("# c\n[SYSTEM]\nline one\n# hidden\nline two\n[TERMS]\nA = Б\nbad line\n")
        self.assertEqual(system, "line one\nline two")
        self.assertEqual(terms, [("A", "Б")])
        empty = Path(self._tmp.name) / "empty.txt"
        empty.write_text("[SYSTEM]\n\n[TERMS]\nFoo = Бар\n", encoding="utf-8")
        loaded = load_instructions(path=empty)
        self.assertEqual(loaded.system, DEFAULT_SYSTEM_PROMPT)
        self.assertEqual(loaded.terms, [("Foo", "Бар")])

    def test_translator_sends_instructions_as_system_prompt(self) -> None:
        _server, base = self._server()
        loaded = load_instructions(REPO)
        translator = Translator({"base_url": base + "/v1", "model": "m", "timeout": 5}, system_prompt=loaded.system)
        translator.translate_block("Use Fireball.", [("Fireball", "Огненный шар")])
        chats = [body for path, body in _FakeOllama.requests if path.endswith("/chat/completions")]
        self.assertEqual(chats[0]["messages"][0], {"role": "system", "content": loaded.system})
        self.assertIn("Fireball = Огненный шар", chats[0]["messages"][1]["content"])

    def test_terms_override_tsv(self) -> None:
        loaded = load_instructions(REPO)
        dictionary = Dictionary(L10N / "ru_exact.tsv", L10N / "ru_stats.tsv", loaded.terms)
        self.assertEqual(dictionary.lookup("Huntress"), "Копейщица")
        self.assertEqual(dictionary.lookup("Ranger"), "Охотница")
        self.assertIn(("Huntress", "Копейщица"), dictionary.terms_in("A Huntress spear build"))

    # ------------------------------------------------------------ glossary

    def test_stat_templates_from_ru_stats(self) -> None:
        stats = compile_stat_templates({"#% to chaos resistance": "#% к сопротивлению хаосу", "Adds # to # Fire Damage": "от # до #"})
        self.assertIn("adds # to # fire damage", stats)
        self.assertEqual(lookup_stat(stats, "+30% to Chaos Resistance"), "+30% к сопротивлению хаосу")
        self.assertEqual(lookup_stat(stats, "Adds 5 to 10.5 Fire Damage"), "от 5 до 10.5")
        self.assertEqual(stat_key("+(10-15)% to  Fire\u00a0Resistance"), ("+#% to fire resistance", ["(10-15)"]))
        self.assertEqual(apply_stat_template("# и #", ["1"]), "1 и #")
        glossary = build_glossary(REPO)
        self.assertEqual(glossary.resolve("+30% to Chaos Resistance"), "+30% к сопротивлению хаосу")
        self.assertEqual(glossary.resolve("20% increased Energy Shield"), "20% увеличение энергетического щита")
        self.assertEqual(glossary.resolve("Huntress"), "Копейщица")
        self.assertEqual(glossary.resolve("Meat Shield II"), "Живой щит II")
        self.assertIsNone(glossary.resolve("Swap to the other weapon set"))

    # ------------------------------------------------------------ extraction

    def test_extract_segments_covers_variants_faq_and_markers(self) -> None:
        segments = {seg["key"]: seg for seg in extract_segments(LEXICAL_PAGE, build_glossary(REPO))}
        para = segments["this build uses fireball to clear packs quickly."]
        self.assertEqual(para["src"], "This build uses ⟦1⟧Fireball⟦/1⟧ to clear packs quickly.")
        self.assertEqual(para["slots"], ["Fireball"])
        self.assertIn("stack energy shield on every slot.", segments)
        variant = segments["swap to ice strike once you reach level twelve."]
        self.assertEqual(variant["src"], "Swap to ⟦1⟧Ice Strike⟦/1⟧ once you reach level twelve.")
        self.assertIn("why do i run out of mana so fast?", segments)
        self.assertIn("use a mana flask and level your mana leech support.", segments)
        self.assertNotIn("huntress", segments, "glossary terms are translated by the overlay, not the LLM")
        self.assertNotIn("main menu entry for the site", segments)
        self.assertNotIn("another article that must not be translated", segments)

    def test_fix_markers(self) -> None:
        src = "Use ⟦1⟧Fireball⟦/1⟧ now."
        self.assertEqual(fix_markers(src, "Используйте ⟦1⟧Огненный шар⟦/1⟧."), "Используйте ⟦1⟧Огненный шар⟦/1⟧.")
        self.assertEqual(fix_markers(src, "Используйте Огненный шар."), "Используйте Огненный шар.")
        self.assertEqual(fix_markers(src, "⟦/1⟧Огненный шар⟦1⟧"), "Огненный шар")
        self.assertEqual(fix_markers("Plain", "Текст ⟦2⟧лишний⟦/2⟧"), "Текст лишний")

    # ------------------------------------------------------------ pre-translation + VRAM

    def test_force_and_stale_sync_refetch_after_http_304(self) -> None:
        class _EtagGuide(BaseHTTPRequestHandler):
            page = LEXICAL_PAGE
            etag = '"guide-v1"'
            last_modified = "Sat, 26 Dec 2026 00:00:00 GMT"
            conditional_hits = 0
            full_hits = 0

            def log_message(self, format: str, *args) -> None:  # noqa: A003
                return

            def do_GET(self) -> None:  # noqa: N802
                inm = self.headers.get("If-None-Match")
                ims = self.headers.get("If-Modified-Since")
                if inm == type(self).etag or ims == type(self).last_modified:
                    type(self).conditional_hits += 1
                    self.send_response(304)
                    self.send_header("ETag", type(self).etag)
                    self.send_header("Last-Modified", type(self).last_modified)
                    self.end_headers()
                    return
                type(self).full_hits += 1
                body = type(self).page.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.send_header("ETag", type(self).etag)
                self.send_header("Last-Modified", type(self).last_modified)
                self.end_headers()
                self.wfile.write(body)

        server = ThreadingHTTPServer(("127.0.0.1", 0), _EtagGuide)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        host, port = server.server_address[:2]
        url = f"http://{host}:{port}/poe2/build-guides/ice-strike"
        save_guides(self.data / "guides.json", [{"id": "ice", "site": "maxroll", "source": url, "status": "active"}])
        meta_path = self.data / "guides" / "ice" / "meta.json"

        code, payload, log = _cli(self.root, self.data, "sync", "--id", "ice", "--identity")
        self.assertEqual(code, 0, log)
        self.assertTrue(payload["results"][0]["ok"], log)
        self.assertGreater(_EtagGuide.full_hits, 0)

        code, payload, log = _cli(self.root, self.data, "--no-translate", "sync", "--id", "ice")
        self.assertEqual(code, 0, log)
        self.assertNotIn("0 chars", log)
        self.assertGreater(_EtagGuide.conditional_hits, 0)
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        self.assertEqual(meta.get("http_etag"), '"guide-v1"')

        full_before_force = _EtagGuide.full_hits
        code, payload, log = _cli(self.root, self.data, "sync", "--id", "ice", "--force", "--identity")
        self.assertEqual(code, 0, log)
        self.assertTrue(payload["results"][0]["ok"], log)
        self.assertNotIn("0 chars", log)
        self.assertGreater(_EtagGuide.full_hits, full_before_force)

        _EtagGuide.page = LEXICAL_PAGE.replace(
            "to clear packs quickly.",
            "to clear packs quickly and safely after the guide was updated.",
        )
        _EtagGuide.etag = '"guide-v2"'
        _EtagGuide.last_modified = "Sun, 27 Dec 2026 00:00:00 GMT"
        code, payload, log = _cli(self.root, self.data, "--no-translate", "sync", "--id", "ice")
        self.assertEqual(code, 0, log)
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        self.assertTrue(meta.get("translation_stale"), meta)
        self.assertEqual(meta.get("http_etag"), '"guide-v2"')

        conditional_before_stale = _EtagGuide.conditional_hits
        full_before_stale = _EtagGuide.full_hits
        code, payload, log = _cli(self.root, self.data, "sync", "--id", "ice", "--identity")
        self.assertEqual(code, 0, log)
        self.assertTrue(payload["results"][0]["ok"], log)
        self.assertNotIn("0 chars", log)
        self.assertGreater(_EtagGuide.conditional_hits, conditional_before_stale)
        self.assertGreater(_EtagGuide.full_hits, full_before_stale)
        refreshed = json.loads(meta_path.read_text(encoding="utf-8"))
        self.assertFalse(refreshed.get("translation_stale"))
        self.assertEqual(refreshed.get("translated_source_hash"), refreshed.get("source_hash"))

    def test_sync_live_guide_writes_map_and_unloads_model(self) -> None:
        _server, base = self._server()
        self._config(base)
        url = base + "/poe2/build-guides/ice-strike"
        save_guides(self.data / "guides.json", [{"id": "ice", "site": "maxroll", "source": url, "status": "active"}])
        code, payload, log = _cli(self.root, self.data, "sync", "--id", "ice")
        self.assertEqual(code, 0, log)
        result = payload["results"][0]
        self.assertTrue(result["ok"], log)
        self.assertGreater(result["translated_blocks"], 0)
        data = load_translations(self.data / "guides" / "ice")
        entry = data["entries"]["this build uses fireball to clear packs quickly."]
        self.assertIn("⟦1⟧", entry["ru"])
        self.assertEqual(entry["slots"], ["Fireball"])
        self.assertFalse((self.data / "guides" / "ice" / "guide.html").exists(), "web guides are not re-rendered")
        posts = [(path, body) for path, body in _FakeOllama.requests if path.startswith("POST")]
        self.assertEqual(posts[-1], ("POST /api/generate", {"model": "translategemma:12b-8k", "keep_alive": 0}))
        chats = [body for path, body in posts if path.endswith("/chat/completions")]
        self.assertEqual(chats[0]["messages"][0]["content"], load_instructions(self.root).system)
        self.assertIn("unload model", log)

        _FakeOllama.requests = []
        code, payload, log = _cli(self.root, self.data, "sync", "--id", "ice", "--force")
        self.assertEqual(code, 0, log)
        self.assertEqual(payload["results"][0]["translated_blocks"], 0)
        self.assertFalse([p for p, _ in _FakeOllama.requests if p.startswith("POST")], "fully cached sync must not touch Ollama")

    def test_model_is_unloaded_when_translation_fails(self) -> None:
        _server, base = self._server()
        self._config(base)
        save_guides(self.data / "guides.json", [{"id": "ice", "site": "maxroll", "source": base + "/g", "status": "active"}])
        _FakeOllama.fail_chat = True
        code, payload, log = _cli(self.root, self.data, "sync", "--id", "ice")
        self.assertNotEqual(code, 0)
        self.assertFalse(payload["ok"])
        self.assertIn(("POST /api/generate", {"model": "translategemma:12b-8k", "keep_alive": 0}), _FakeOllama.requests)

    def test_session_unloads_and_stops_owned_ollama(self) -> None:
        _server, base = self._server()
        session = OllamaSession(base + "/v1", "qwen", timeout=5)
        self.assertEqual(session.root, base)
        session.ensure()
        fake = mock.Mock()
        fake.poll.return_value = None
        session.process = fake
        with mock.patch.object(ollama.subprocess, "run"):
            session.close()
        self.assertIn(("POST /api/generate", {"model": "qwen", "keep_alive": 0}), _FakeOllama.requests)
        fake.terminate.assert_called_once()
        self.assertIsNone(session.process)
        self.assertEqual(api_root("http://localhost:11434/v1/"), "http://localhost:11434")

    def test_session_starts_ollama_only_when_needed(self) -> None:
        session = OllamaSession("http://localhost:11434/v1", "qwen")
        with mock.patch.object(session, "ping", return_value=True), mock.patch.object(ollama.subprocess, "Popen") as popen:
            session.ensure()
        popen.assert_not_called()
        session = OllamaSession("http://localhost:11434/v1", "qwen")
        alive = iter([False, True])
        with mock.patch.object(session, "ping", side_effect=lambda: next(alive)), \
                mock.patch.object(ollama, "find_ollama", return_value="/usr/bin/ollama"), \
                mock.patch.object(ollama.subprocess, "Popen") as popen, mock.patch.object(ollama.time, "sleep"):
            popen.return_value.poll.return_value = None
            session.ensure()
        popen.assert_called_once()
        self.assertEqual(popen.call_args.args[0], ["/usr/bin/ollama", "serve"])
        self.assertFalse(OllamaSession("https://api.example.com/v1", "m").enabled)

    # ------------------------------------------------------------ extension payload

    def test_extension_payload(self) -> None:
        set_data_dir(self.data)
        guide = self.data / "guides" / "ice"
        save_translations(
            guide,
            guide_id="ice",
            url="https://maxroll.gg/poe2/x",
            model="m",
            generated="now",
            entries={
                "use fireball now.": {"en": "Use Fireball now.", "src": "Use ⟦1⟧Fireball⟦/1⟧ now.", "ru": "Используйте ⟦1⟧Огненный шар⟦/1⟧.", "slots": ["Fireball"]},
                "plain text.": {"en": "Plain text.", "src": "Plain text.", "ru": "Простой текст."},
            },
        )
        ext = self.data / "browser_extension"
        info = build_extension(self.root, ext, [{"id": "ice"}], open_id="ice", mode="ru")
        self.assertEqual(info["entries"], 2)
        manifest = json.loads((ext / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["manifest_version"], 3)
        self.assertEqual(manifest["content_scripts"][0]["js"], [GLOSSARY_JS, TRANSLATIONS_JS, "content.js"])
        self.assertTrue((ext / "content.js").is_file())
        translations = _js_payload(ext / TRANSLATIONS_JS, "__POB_RU_TRANSLATIONS")
        self.assertEqual(translations["entries"]["use fireball now."], ["Используйте ⟦1⟧Огненный шар⟦/1⟧.", "Fireball"])
        self.assertEqual(translations["entries"]["plain text."], "Простой текст.")
        self.assertEqual(translations["defaultMode"], "ru")
        self.assertEqual(json.loads((ext / TRANSLATIONS_JSON).read_text(encoding="utf-8"))["stamp"], translations["stamp"])
        glossary = _js_payload(ext / GLOSSARY_JS, "__POB_RU_GLOSSARY")
        self.assertEqual(glossary["exact"]["Huntress"], "Копейщица")
        self.assertEqual(glossary["exact"]["Fireball"], "Огненный шар")
        self.assertEqual(glossary["stats"]["#% to chaos resistance"], "#% к сопротивлению хаосу")
        self.assertNotIn("increased", glossary["exact"])

        again = build_extension(self.root, ext, [{"id": "ice"}], open_id="ice", mode="en")
        self.assertFalse(again["glossary"]["rebuilt"], "glossary is cached until the TSVs change")
        self.assertEqual(_js_payload(ext / TRANSLATIONS_JS, "__POB_RU_TRANSLATIONS")["defaultMode"], "en")
        self.assertEqual(dict(overlay_entries({"entries": {"k": {"ru": "x ⟦1⟧y⟦/1⟧", "slots": ["Y"]}}})), {"k": ["x ⟦1⟧y⟦/1⟧", "Y"]})

    def test_frozen_exe_finds_bundled_template(self) -> None:
        bundle = Path(self._tmp.name) / "meipass"
        (bundle / "extension").mkdir(parents=True)
        (bundle / "extension" / "manifest.json").write_text("{}", encoding="utf-8")
        with mock.patch.object(paths.sys, "_MEIPASS", str(bundle), create=True):
            self.assertEqual(paths.extension_template_dir(), bundle / "extension")
        self.assertEqual(paths.extension_template_dir(), PACKAGE / "extension")

    # ------------------------------------------------------------ open (no Ollama)

    def test_open_launches_live_site_without_touching_ollama(self) -> None:
        url = "https://maxroll.gg/poe2/build-guides/ice-strike"
        save_guides(self.data / "guides.json", [{"id": "ice", "site": "maxroll", "source": url, "status": "active"}])
        browser = launcher.Browser("/opt/edge/msedge", "edge")

        def forbidden(*_args, **_kwargs):
            raise AssertionError("open must not contact Ollama or any server")

        with mock.patch.object(launcher, "find_browser", return_value=browser), \
                mock.patch.object(launcher, "spawn_detached") as spawn, \
                mock.patch.object(urllib.request, "urlopen", side_effect=forbidden), \
                mock.patch.object(OllamaSession, "ensure", side_effect=forbidden), \
                mock.patch.object(OllamaSession, "unload", side_effect=forbidden), \
                mock.patch.object(ollama.subprocess, "Popen", side_effect=forbidden):
            code, payload, log = _cli(self.root, self.data, "open", "--id", "ice")
            self.assertEqual(code, 0, log)
            command = spawn.call_args.args[0]
            ext = self.data / "browser_extension"
            self.assertEqual(command[0], browser.path)
            self.assertIn(f"--load-extension={ext.resolve()}", command)
            self.assertIn(f"--user-data-dir={(self.data / 'browser_profile').resolve()}", command)
            self.assertEqual(command[-1], f"--app={url}")
            self.assertTrue(payload["overlay"])
            self.assertFalse(payload["has_translation"])
            self.assertEqual(payload["mode"], "ru")
            self.assertTrue((ext / "content.js").is_file())

            code, payload, log = _cli(self.root, self.data, "--no-translate", "open", "--id", "ice")
            self.assertEqual(code, 0, log)
            self.assertEqual(payload["mode"], "en")
            self.assertEqual(_js_payload(ext / TRANSLATIONS_JS, "__POB_RU_TRANSLATIONS")["defaultMode"], "en")

        save_guides(self.data / "guides.json", [{"id": "local", "site": "other", "source": "C:/g.html", "status": "active"}])
        code, payload, _log = _cli(self.root, self.data, "open", "--id", "local")
        self.assertNotEqual(code, 0)
        self.assertIn("web guides only", payload["error"])

    def test_browser_flags(self) -> None:
        ext, profile = Path("/x/ext"), Path("/x/profile")
        edge = launcher.browser_command(launcher.Browser("msedge.exe", "edge"), "https://a", ext, profile)
        chrome = launcher.browser_command(launcher.Browser("chrome.exe", "chrome"), "https://a", ext, profile)
        self.assertNotIn("--enable-unsafe-extension-debugging", edge)
        self.assertIn("--enable-unsafe-extension-debugging", chrome)
        self.assertIn(f"--disable-extensions-except={ext}", chrome)
        with mock.patch.object(launcher, "find_browser", return_value=None), mock.patch.object(launcher.webbrowser, "open") as fallback:
            result = launcher.open_live_guide("https://a", ext, profile)
        fallback.assert_called_once_with("https://a")
        self.assertFalse(result["overlay"])

    def test_export_import_translation_map(self) -> None:
        set_data_dir(self.data)
        save_translations(self.data / "guides" / "ice", guide_id="ice", url="u", model="m", generated="g",
                          entries={"a b": {"en": "A b", "src": "A b", "ru": "А б"}})
        for suffix in (".json", ".zip"):
            dest = Path(self._tmp.name) / f"pack{suffix}"
            export_guide(self.root, "ice", dest)
            import_guide(self.root, "copy" + suffix, dest)
            self.assertEqual(load_translations(self.data / "guides" / ("copy" + suffix))["entries"]["a b"]["ru"], "А б")

    # ------------------------------------------------------------ content.js parity

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_content_script_matches_python_glossary(self) -> None:
        set_data_dir(self.data)
        ext = self.data / "browser_extension"
        build_extension(self.root, ext, [], mode="ru")
        samples = [
            "+30% to Chaos Resistance",
            "20% increased Energy Shield",
            "+(10-15)% to Fire Resistance",
            "Adds 5 to 10 Fire Damage",
            "Huntress",
            "Ranger",
            "fireball",
            "Meat Shield II",
            "Spirit:",
            "Swap to the other weapon set",
        ]
        script = (
            "const vm=require('vm'),fs=require('fs');const ctx={};vm.createContext(ctx);"
            f"for(const f of ['{GLOSSARY_JS}','content.js'])vm.runInContext(fs.readFileSync(require('path').join(process.argv[1],f),'utf8'),ctx);"
            "const o=ctx.__pobRuOverlay;const samples=JSON.parse(process.argv[2]);"
            "console.log(JSON.stringify({resolved:samples.map(s=>o.resolve(s)),"
            "lines:['Cost: (7-49) Mana per second','Requires: Spirit, Armour',"
            "'Note: having extra elemental resistances over your cap helps a lot'].map(s=>o.resolveLine(s)),"
            "key:o.normKey('  Use\\u00a0Fireball\\u200b NOW '),"
            "tpl:o.parseTemplate('Используйте ⟦1⟧Огненный шар⟦/1⟧ сейчас.')}))"
        )
        out = subprocess.run(
            ["node", "-e", script, str(ext), json.dumps(samples)],
            capture_output=True, text=True, encoding="utf-8", timeout=60, check=True,
        ).stdout
        result = json.loads(out)
        glossary = build_glossary(self.root)
        self.assertEqual(result["resolved"], [glossary.resolve(s) for s in samples])
        self.assertEqual(result["key"], "use fireball now")
        self.assertEqual(result["lines"], ["Расход: (7-49) Mana per second", "Требуется: Дух, Броня", None])
        self.assertEqual(
            result["tpl"],
            [{"k": None, "text": "Используйте "}, {"k": 1, "text": "Огненный шар"}, {"k": None, "text": " сейчас."}],
        )


if __name__ == "__main__":
    unittest.main()
