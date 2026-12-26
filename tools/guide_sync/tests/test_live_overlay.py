"""Tests for live web guides: bundled instructions, overlay payload, VRAM unload, launch."""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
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
from cache import TranslationCache
from overlay import extract_segments, load_translations, overlay_entries, save_translations, translate_segments  # noqa: E402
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


def _ws_accept(key: str) -> str:
    return base64.b64encode(hashlib.sha1((key + launcher.WS_GUID).encode("ascii")).digest()).decode("ascii")


def _read_http_head(conn: socket.socket) -> bytes:
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = conn.recv(4096)
        if not chunk:
            break
        data += chunk
    return data


def _server_ws_frame(payload: bytes, opcode: int = 1) -> bytes:
    header = bytearray([0x80 | opcode])
    length = len(payload)
    if length < 126:
        header.append(length)
    elif length < 65536:
        header.append(126)
        header.extend(length.to_bytes(2, "big"))
    else:
        header.append(127)
        header.extend(length.to_bytes(8, "big"))
    return bytes(header) + payload


def _read_client_message(conn: socket.socket) -> tuple[int, bytes]:
    buf = b""
    frames = []
    while True:
        parsed, buf = launcher.decode_ws_frame(buf)
        if parsed is None:
            chunk = conn.recv(65536)
            if not chunk:
                raise ConnectionError("client closed")
            buf += chunk
            continue
        frames.append(parsed)
        if frames[0][1] or parsed[1]:
            return launcher.decode_ws_message(frames)


class _FakeCdpJsonRpc:
    """Tiny CDP stand-in that answers JSON-RPC, including a fragmented reply."""

    def __init__(self) -> None:
        self.methods: list[str] = []
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(4)
        self.port = int(self._sock.getsockname()[1])
        self.ws_url = f"ws://127.0.0.1:{self.port}/devtools/page/test"
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def close(self) -> None:
        try:
            self._sock.close()
        except OSError:
            pass

    def _serve(self) -> None:
        try:
            conn, _addr = self._sock.accept()
        except OSError:
            return
        with conn:
            head = _read_http_head(conn).decode("latin1", "replace")
            key = ""
            for line in head.split("\r\n"):
                if line.lower().startswith("sec-websocket-key:"):
                    key = line.split(":", 1)[1].strip()
            conn.sendall(
                (
                    "HTTP/1.1 101 Switching Protocols\r\n"
                    "Upgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    f"Sec-WebSocket-Accept: {_ws_accept(key)}\r\n"
                    "\r\n"
                ).encode("ascii")
            )
            while True:
                try:
                    opcode, payload = _read_client_message(conn)
                except (ConnectionError, OSError, launcher.CdpError):
                    return
                if opcode == launcher.OPCODE_CLOSE:
                    return
                message = json.loads(payload.decode("utf-8"))
                method = str(message.get("method") or "")
                self.methods.append(method)
                result: dict = {}
                if method == "Page.addScriptToEvaluateOnNewDocument":
                    result = {"identifier": "1"}
                elif method == "Runtime.evaluate":
                    expression = str((message.get("params") or {}).get("expression") or "")
                    if expression == "location.href":
                        result = {"result": {"type": "string", "value": "https://example.com/"}}
                    elif expression == "Boolean(window.__pobRuOverlay)":
                        result = {"result": {"type": "boolean", "value": True}}
                    else:
                        result = {"result": {"type": "number", "value": 2}}
                reply = json.dumps({"id": message.get("id"), "result": result}).encode("utf-8")
                if method == "Runtime.evaluate" and len(reply) > 2:
                    mid = len(reply) // 2
                    first = bytearray(_server_ws_frame(reply[:mid], opcode=1))
                    first[0] = 0x01  # FIN=0, text opcode
                    conn.sendall(bytes(first))
                    conn.sendall(_server_ws_frame(reply[mid:], opcode=0))
                else:
                    conn.sendall(_server_ws_frame(reply))


class _FakeCdpBrowser:
    """HTTP + WebSocket CDP endpoint used instead of a real Edge process."""

    def __init__(self, url: str) -> None:
        self.url = url
        self.methods: list[str] = []
        self.new_tabs = 0
        self.port = 0
        self._sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._alive = False
        self._lock = threading.Lock()
        self.add_script_live: dict[str, int] = {}
        self.overlay_live: dict[str, bool] = {}
        self._targets = [
            {
                "id": "page-1",
                "type": "page",
                "url": url,
                "webSocketDebuggerUrl": "",
            }
        ]

    def start_from_command(self, command: list[str]) -> None:
        port = None
        for arg in command:
            if arg.startswith("--remote-debugging-port="):
                port = int(arg.split("=", 1)[1])
        if port is None:
            raise AssertionError(f"missing debug port in {command}")
        self.start(port)

    def start(self, port: int) -> None:
        if self._alive:
            return
        self.port = port
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind(("127.0.0.1", port))
        self._sock.listen(8)
        self._alive = True
        self._targets[0]["webSocketDebuggerUrl"] = f"ws://127.0.0.1:{port}/devtools/page/page-1"
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._alive = False
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass

    def reload_page(self, target_id: str = "page-1") -> None:
        """Drop the current document. Overlay survives only while addScript is still registered."""
        with self._lock:
            registered = self.add_script_live.get(target_id, 0) > 0
            self.overlay_live[target_id] = registered

    def _serve(self) -> None:
        assert self._sock is not None
        while self._alive:
            try:
                conn, _addr = self._sock.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn: socket.socket) -> None:
        with conn:
            raw = _read_http_head(conn)
            head = raw.decode("latin1", "replace")
            request_line = head.split("\r\n", 1)[0]
            parts = request_line.split(" ")
            method = parts[0] if parts else "GET"
            path = parts[1] if len(parts) > 1 else "/"
            if "upgrade: websocket" in head.lower():
                self._websocket(conn, head, path)
                return
            body = b""
            status = "200 OK"
            if path.startswith("/json/version"):
                body = json.dumps(
                    {
                        "Browser": "FakeEdge/159",
                        "webSocketDebuggerUrl": f"ws://127.0.0.1:{self.port}/devtools/browser",
                    }
                ).encode()
            elif path.startswith("/json/list"):
                body = json.dumps(self._targets).encode()
            elif path.startswith("/json/new"):
                self.new_tabs += 1
                target_id = f"page-{self.new_tabs + 1}"
                target = {
                    "id": target_id,
                    "type": "page",
                    "url": self.url,
                    "webSocketDebuggerUrl": f"ws://127.0.0.1:{self.port}/devtools/page/{target_id}",
                }
                self._targets.append(target)
                body = json.dumps(target).encode()
            else:
                status = "404 Not Found"
                body = b"{}"
            conn.sendall(
                (
                    f"HTTP/1.1 {status}\r\n"
                    "Content-Type: application/json\r\n"
                    f"Content-Length: {len(body)}\r\n"
                    "Connection: close\r\n"
                    "\r\n"
                ).encode("ascii")
                + body
            )

    def _target_id_from_path(self, path: str) -> str:
        marker = "/devtools/page/"
        if marker in path:
            return path.split(marker, 1)[1].split("?", 1)[0] or "page-1"
        return "page-1"

    def _websocket(self, conn: socket.socket, head: str, path: str = "") -> None:
        target_id = self._target_id_from_path(path)
        key = ""
        for line in head.split("\r\n"):
            if line.lower().startswith("sec-websocket-key:"):
                key = line.split(":", 1)[1].strip()
        conn.sendall(
            (
                "HTTP/1.1 101 Switching Protocols\r\n"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Accept: {_ws_accept(key)}\r\n"
                "\r\n"
            ).encode("ascii")
        )
        registered_here = False
        try:
            while True:
                try:
                    opcode, payload = _read_client_message(conn)
                except (ConnectionError, OSError, launcher.CdpError):
                    return
                if opcode == launcher.OPCODE_CLOSE:
                    return
                message = json.loads(payload.decode("utf-8"))
                method = str(message.get("method") or "")
                self.methods.append(method)
                result: dict = {}
                if method == "Page.addScriptToEvaluateOnNewDocument":
                    result = {"identifier": "script-1"}
                    with self._lock:
                        self.add_script_live[target_id] = self.add_script_live.get(target_id, 0) + 1
                    registered_here = True
                elif method == "Runtime.evaluate":
                    expression = str((message.get("params") or {}).get("expression") or "")
                    if expression == "location.href":
                        result = {"result": {"type": "string", "value": self.url}}
                    elif expression == "Boolean(window.__pobRuOverlay)":
                        with self._lock:
                            value = bool(self.overlay_live.get(target_id))
                        result = {"result": {"type": "boolean", "value": value}}
                    else:
                        if "content.js" in expression or "__pobRuOverlay" in expression or "POB_RU" in expression:
                            with self._lock:
                                self.overlay_live[target_id] = True
                        result = {"result": {"type": "undefined"}}
                reply = json.dumps({"id": message.get("id"), "result": result}).encode("utf-8")
                conn.sendall(_server_ws_frame(reply))
        finally:
            if registered_here:
                with self._lock:
                    left = self.add_script_live.get(target_id, 1) - 1
                    self.add_script_live[target_id] = max(0, left)


class LiveOverlayTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        tmp = Path(self._tmp.name)
        self.root = _write_root(tmp / "repo")
        self.data = tmp / "data"
        self.data.mkdir()
        self._old_progress = pipeline.progress_path
        pipeline.progress_path = lambda: tmp / ".progress.txt"
        self._watch_profiles: list[Path] = []
        _FakeOllama.requests = []
        _FakeOllama.fail_chat = False
        _FakeOllama.page = LEXICAL_PAGE

    def tearDown(self) -> None:
        for profile in self._watch_profiles:
            self._stop_watcher(profile)
        pipeline.progress_path = self._old_progress
        set_data_dir(None)
        self._tmp.cleanup()

    def _stop_watcher(self, profile: Path) -> None:
        status = launcher.read_watch_status(profile)
        try:
            pid = int(status.get("pid") or 0)
        except (TypeError, ValueError):
            pid = 0
        if pid and pid != os.getpid() and launcher.process_alive(pid):
            try:
                os.kill(pid, signal.SIGTERM)
            except OSError:
                return
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline and launcher.process_alive(pid):
                time.sleep(0.05)
            waitpid = getattr(os, "waitpid", None)
            wnohang = getattr(os, "WNOHANG", None)
            if callable(waitpid) and wnohang is not None:
                try:
                    waitpid(pid, wnohang)
                except OSError:
                    pass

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
        code, payload, log = _cli(self.root, self.data, "sync", "--id", "ice")
        self.assertEqual(code, 0, log)
        self.assertEqual(payload["results"][0]["translated_blocks"], 0)
        self.assertFalse([p for p, _ in _FakeOllama.requests if p.startswith("POST")], "unchanged sync must not touch Ollama")

        _FakeOllama.requests = []
        code, payload, log = _cli(self.root, self.data, "sync", "--id", "ice", "--force")
        self.assertEqual(code, 0, log)
        self.assertGreater(payload["results"][0]["translated_blocks"], 0, log)
        self.assertEqual(payload["results"][0]["cached_blocks"], 0, log)
        self.assertTrue([p for p, _ in _FakeOllama.requests if p.startswith("POST")], "sync --force must retranslate and call Ollama")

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
        fake = _FakeCdpBrowser(url)
        self.addCleanup(fake.close)

        def forbidden(*_args, **_kwargs):
            raise AssertionError("open must not contact Ollama")

        original_spawn = launcher.spawn_detached
        profile = (self.data / "browser_profile").resolve()
        self._watch_profiles.append(profile)

        def spawn(command):
            if "cdp-watch" in command:
                return original_spawn(command)
            fake.start_from_command(command)
            return mock.Mock()

        with mock.patch.object(launcher, "find_browser", return_value=browser), \
                mock.patch.object(launcher, "spawn_detached", side_effect=spawn) as spawned, \
                mock.patch.object(OllamaSession, "ensure", side_effect=forbidden), \
                mock.patch.object(OllamaSession, "unload", side_effect=forbidden):
            code, payload, log = _cli(self.root, self.data, "open", "--id", "ice")
            self.assertEqual(code, 0, log)
            browser_commands = [call.args[0] for call in spawned.call_args_list if call.args and call.args[0] and call.args[0][0] == browser.path]
            self.assertTrue(browser_commands, spawned.call_args_list)
            command = browser_commands[0]
            ext = self.data / "browser_extension"
            self.assertEqual(command[0], browser.path)
            first_watcher = payload.get("watcher_pid")
            self.assertTrue(first_watcher, payload)
            self.assertNotIn("--load-extension", " ".join(command))
            self.assertIn(f"--user-data-dir={(self.data / 'browser_profile').resolve()}", command)
            self.assertTrue(any(arg.startswith("--remote-debugging-port=") for arg in command))
            self.assertEqual(command[-1], f"--app={url}")
            self.assertTrue(payload["overlay"], log)
            self.assertEqual(payload.get("overlay_method"), "cdp")
            self.assertFalse(payload["has_translation"])
            self.assertEqual(payload["mode"], "ru")
            self.assertTrue((ext / "content.js").is_file())
            self.assertIn("Page.addScriptToEvaluateOnNewDocument", fake.methods)
            self.assertGreaterEqual(fake.methods.count("Runtime.evaluate"), 3)

            spawned.reset_mock()
            code, payload, log = _cli(self.root, self.data, "--no-translate", "open", "--id", "ice")
            self.assertEqual(code, 0, log)
            self.assertEqual(payload["mode"], "en")
            self.assertTrue(payload["overlay"], log)
            self.assertTrue(payload.get("reused_browser"), payload)
            spawned.assert_not_called()
            self.assertEqual(_js_payload(ext / TRANSLATIONS_JS, "__POB_RU_TRANSLATIONS")["defaultMode"], "en")
            self.assertGreaterEqual(fake.new_tabs, 1)
            self.assertTrue(launcher.watcher_alive(profile), "second open must reuse the live watcher")
            self.assertEqual(payload.get("watcher_pid"), first_watcher)

        save_guides(self.data / "guides.json", [{"id": "local", "site": "other", "source": "C:/g.html", "status": "active"}])
        code, payload, _log = _cli(self.root, self.data, "open", "--id", "local")
        self.assertNotEqual(code, 0)
        self.assertIn("web guides only", payload["error"])

    def test_browser_flags(self) -> None:
        ext, profile = Path("/x/ext"), Path("/x/profile")
        edge = launcher.browser_command(launcher.Browser("msedge.exe", "edge"), "https://a", profile, 9333)
        chrome = launcher.browser_command(launcher.Browser("chrome.exe", "chrome"), "https://a", profile, 9333)
        self.assertIn("--remote-debugging-port=9333", edge)
        self.assertIn("--remote-debugging-port=9333", chrome)
        self.assertNotIn("--load-extension", " ".join(edge + chrome))
        self.assertNotIn("--enable-unsafe-extension-debugging", chrome)
        with mock.patch.object(launcher, "find_browser", return_value=None), mock.patch.object(launcher.webbrowser, "open") as fallback:
            result = launcher.open_live_guide("https://a", ext, profile)
        fallback.assert_called_once_with("https://a")
        self.assertFalse(result["overlay"])

    def test_cdp_websocket_framing_and_json_rpc(self) -> None:
        small = launcher.encode_ws_frame(b'{"id":1}', mask_key=b"\x01\x02\x03\x04")
        parsed, rest = launcher.decode_ws_frame(small)
        self.assertEqual(rest, b"")
        self.assertEqual(parsed[0], launcher.OPCODE_TEXT)
        self.assertTrue(parsed[1])
        self.assertEqual(parsed[2], b'{"id":1}')

        medium = b"x" * 200
        parsed, rest = launcher.decode_ws_frame(launcher.encode_ws_frame(medium, mask_key=b"abcd"))
        self.assertEqual(parsed[2], medium)
        self.assertEqual(rest, b"")

        large = b"y" * 70000
        encoded = launcher.encode_ws_frame(large, mask_key=b"mask")
        self.assertEqual(encoded[1] & 0x7F, 127)
        parsed, rest = launcher.decode_ws_frame(encoded)
        self.assertEqual(parsed[2], large)

        first = launcher.encode_ws_frame(b'{"id":', opcode=launcher.OPCODE_TEXT, fin=False, mask_key=b"1234")
        second = launcher.encode_ws_frame(b"7}", opcode=launcher.OPCODE_CONTINUATION, fin=True, mask_key=b"1234")
        frame1, leftover = launcher.decode_ws_frame(first + second)
        frame2, leftover = launcher.decode_ws_frame(leftover)
        self.assertEqual(leftover, b"")
        opcode, payload = launcher.decode_ws_message([frame1, frame2])
        self.assertEqual(opcode, launcher.OPCODE_TEXT)
        self.assertEqual(payload, b'{"id":7}')

        server = _FakeCdpJsonRpc()
        self.addCleanup(server.close)
        client = launcher.connect_cdp(server.ws_url)
        self.addCleanup(client.close)
        enabled = client.call("Page.enable", {})
        self.assertEqual(enabled, {})
        added = client.call("Page.addScriptToEvaluateOnNewDocument", {"source": "window.__x=1"})
        self.assertEqual(added.get("identifier"), "1")
        evaluated = client.call("Runtime.evaluate", {"expression": "1+1", "returnByValue": True})
        self.assertEqual(evaluated.get("result", {}).get("value"), 2)
        self.assertTrue(launcher._url_matches("https://maxroll.gg/poe2/build-guides/ice-strike", "https://maxroll.gg/poe2/build-guides/ice-strike"))
        self.assertFalse(launcher._url_matches("https://maxroll.gg/", "https://maxroll.gg/poe2/build-guides/ice-strike"))
        self.assertFalse(launcher._url_matches("about:blank", "https://maxroll.gg/poe2/build-guides/ice-strike"))
        parsed = launcher.script_for_new_document(
            "glossary_data.js",
            'globalThis.__POB_RU_GLOSSARY = {"exact":{"A":"Б"}};\n',
        )
        self.assertIn("JSON.parse(", parsed)
        self.assertIn("__POB_RU_GLOSSARY", parsed)
        self.assertEqual(server.methods, ["Page.enable", "Page.addScriptToEvaluateOnNewDocument", "Runtime.evaluate"])

    def test_force_sync_ignores_translation_cache(self) -> None:
        class _Recorder:
            identity = False
            model = "m"
            ignore_cache = False

            def __init__(self) -> None:
                self.calls = 0

            def translate_batch(self, items):
                self.calls += 1
                return ["RU:" + text for text, _terms in items]

            def translate_block(self, text, terms):
                self.calls += 1
                return "RU:" + text

        dictionary = Dictionary(L10N / "ru_exact.tsv", L10N / "ru_stats.tsv")
        cache = TranslationCache(self.data / "translation_cache.json")
        segments = [{"key": "use fireball now.", "en": "Use Fireball now.", "src": "Use Fireball now.", "slots": []}]
        translator = _Recorder()
        _entries, translated, cached = translate_segments(segments, dictionary, cache, translator)
        self.assertEqual(translated, 1)
        self.assertEqual(cached, 0)
        self.assertEqual(translator.calls, 1)
        cache.save()

        translator.calls = 0
        _entries, translated, cached = translate_segments(segments, dictionary, cache, translator)
        self.assertEqual(translated, 0)
        self.assertEqual(cached, 1)
        self.assertEqual(translator.calls, 0)

        translator.calls = 0
        translator.ignore_cache = True
        _entries, translated, cached = translate_segments(segments, dictionary, cache, translator, ignore_cache=True)
        self.assertEqual(translated, 1)
        self.assertEqual(cached, 0)
        self.assertEqual(translator.calls, 1)
        self.assertEqual(cache.get(segments[0]["digest"]), "RU:Use Fireball now.")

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

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_content_script_starts_on_interactive_and_is_idempotent(self) -> None:
        set_data_dir(self.data)
        ext = self.data / "browser_extension"
        build_extension(self.root, ext, [], mode="ru")
        script = r"""
const vm = require('vm');
const fs = require('fs');
const path = require('path');
const dir = process.argv[1];

function makeDom(readyState) {
  const hosts = [];
  const listeners = {};
  const documentElement = {
    nodeType: 1, tagName: 'HTML', localName: 'html', firstChild: null,
    appendChild(node) { hosts.push(node); node.parentElement = this; return node; },
  };
  const body = {
    nodeType: 1, tagName: 'BODY', localName: 'body', firstChild: null, parentElement: documentElement,
    querySelector() { return null; },
  };
  documentElement.firstChild = body;
  const document = {
    readyState,
    documentElement,
    body,
    addEventListener(name, fn) { (listeners[name] ||= []).push(fn); },
    createElement(tag) {
      const button = {
        title: '',
        addEventListener() {},
        querySelectorAll() {
          return [
            { dataset: { mode: 'ru' }, className: '' },
            { dataset: { mode: 'en' }, className: '' },
          ];
        },
      };
      return {
        nodeType: 1,
        tagName: String(tag).toUpperCase(),
        localName: String(tag).toLowerCase(),
        style: {},
        attachShadow() {
          return { innerHTML: '', querySelector() { return button; } };
        },
      };
    },
    querySelector(sel) { return hosts.find((host) => host.localName === sel) || null; },
  };
  return { document, hosts, fire(name) { for (const fn of listeners[name] || []) fn(); }, listeners };
}

function load(ctx) {
  for (const file of ['glossary_data.js', 'translations_data.js', 'content.js']) {
    vm.runInContext(fs.readFileSync(path.join(dir, file), 'utf8'), ctx);
  }
}

(async () => {
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const interactive = makeDom('interactive');
  const ctx = {
    document: interactive.document,
    MutationObserver: class { observe() {} disconnect() {} takeRecords() { return []; } },
    setTimeout, clearTimeout, console, Map, Set, WeakMap, Promise, JSON, URL,
  };
  ctx.globalThis = ctx;
  ctx.window = ctx;
  vm.createContext(ctx);
  load(ctx);
  await sleep(50);
  if (interactive.hosts.length !== 0) {
    throw new Error('overlay started before the hydration pause');
  }
  await sleep(350);
  if (interactive.hosts.length !== 1) {
    throw new Error('interactive page did not start overlay, hosts=' + interactive.hosts.length);
  }
  if ((interactive.listeners.load || []).length) {
    throw new Error('overlay still waits for window load');
  }
  load(ctx);
  await sleep(50);
  if (interactive.hosts.length !== 1) {
    throw new Error('second inject duplicated the RU/EN host');
  }

  const loading = makeDom('loading');
  const ctx2 = {
    document: loading.document,
    MutationObserver: class { observe() {} disconnect() {} takeRecords() { return []; } },
    setTimeout, clearTimeout, console, Map, Set, WeakMap, Promise, JSON, URL,
  };
  ctx2.globalThis = ctx2;
  ctx2.window = ctx2;
  vm.createContext(ctx2);
  load(ctx2);
  await sleep(350);
  if (loading.hosts.length !== 0) {
    throw new Error('loading page started overlay before DOMContentLoaded');
  }
  loading.fire('DOMContentLoaded');
  await sleep(350);
  if (loading.hosts.length !== 1) {
    throw new Error('DOMContentLoaded did not start overlay');
  }
  console.log(JSON.stringify({ ok: true, hosts: interactive.hosts.length }));
})().catch((err) => { console.error(err); process.exit(1); });
"""
        out = subprocess.run(
            ["node", "-e", script, str(ext)],
            capture_output=True, text=True, encoding="utf-8", timeout=20, check=False,
        )
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertEqual(json.loads(out.stdout)["hosts"], 1)

    def _write_overlay_ext(self, ext: Path) -> None:
        ext.mkdir(parents=True, exist_ok=True)
        (ext / "glossary_data.js").write_text('globalThis.__POB_RU_GLOSSARY = {"exact":{},"stats":{}};\n', encoding="utf-8")
        (ext / "translations_data.js").write_text(
            'globalThis.__POB_RU_TRANSLATIONS = {"entries":{"hello world.":"привет мир."},"defaultMode":"ru","stamp":"t"};\n',
            encoding="utf-8",
        )
        shutil.copy(PACKAGE / "extension" / "content.js", ext / "content.js")

    def test_add_script_survives_reload_while_watcher_holds_session(self) -> None:
        url = "https://example.com/guide"
        fake = _FakeCdpBrowser(url)
        self.addCleanup(fake.close)
        port = launcher.free_local_port()
        fake.start(port)
        profile = Path(self._tmp.name) / "watch-profile"
        ext = Path(self._tmp.name) / "watch-ext"
        profile.mkdir()
        self._write_overlay_ext(ext)
        self._watch_profiles.append(profile)
        launcher.save_cdp_port(profile, port)
        worker = launcher.spawn_watcher(launcher.watcher_command(profile, ext, port))
        self.addCleanup(lambda: worker.poll() is None and worker.terminate())
        self.assertTrue(launcher.wait_for_watcher_overlay(profile, "page-1", timeout=8), launcher.read_watch_status(profile))
        self.assertTrue(fake.overlay_live.get("page-1"))
        self.assertGreater(fake.add_script_live.get("page-1", 0), 0)
        fake.reload_page("page-1")
        self.assertTrue(fake.overlay_live.get("page-1"), "reload must keep overlay while watcher holds addScript")
        fake.close()
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline and worker.poll() is None:
            time.sleep(0.05)
        self.assertIsNotNone(worker.poll(), "watcher must exit after the browser CDP endpoint dies")
        self.assertFalse(launcher.read_watch_status(profile).get("running"))

    def test_reload_loses_overlay_after_cdp_socket_closes(self) -> None:
        url = "https://example.com/guide"
        fake = _FakeCdpBrowser(url)
        self.addCleanup(fake.close)
        port = launcher.free_local_port()
        fake.start(port)
        ext = Path(self._tmp.name) / "closed-ext"
        self._write_overlay_ext(ext)
        target = fake._targets[0]
        launcher.inject_overlay(str(target["webSocketDebuggerUrl"]), ext, url)
        self.assertTrue(fake.overlay_live.get("page-1"))
        self.assertEqual(fake.add_script_live.get("page-1", 0), 0)
        fake.reload_page("page-1")
        self.assertFalse(fake.overlay_live.get("page-1"))

    @unittest.skipUnless(
        shutil.which("google-chrome") or shutil.which("google-chrome-stable") or shutil.which("chromium"),
        "Chrome is not installed",
    )
    def test_live_headless_chrome_reload_keeps_overlay(self) -> None:
        class _Page(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args) -> None:  # noqa: A003
                return

            def do_GET(self) -> None:  # noqa: N802
                body = b"<!DOCTYPE html><html><body><p>Hello world.</p></body></html>"
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        server = ThreadingHTTPServer(("127.0.0.1", 0), _Page)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        host, port = server.server_address[:2]
        url = f"http://{host}:{port}/guide"
        ext = Path(self._tmp.name) / "live-ext"
        profile = Path(self._tmp.name) / "live-profile"
        self._write_overlay_ext(ext)
        profile.mkdir()
        self._watch_profiles.append(profile)
        chrome = shutil.which("google-chrome") or shutil.which("google-chrome-stable") or shutil.which("chromium")
        browser = launcher.Browser(str(chrome), "chrome")
        original_spawn = launcher.spawn_detached
        chrome_proc: dict[str, subprocess.Popen] = {}

        def spawn(command: list[str]) -> subprocess.Popen:
            if "cdp-watch" in command:
                return original_spawn(command)
            headed = [command[0], "--headless=new", "--disable-gpu", "--no-sandbox", *command[1:]]
            proc = original_spawn(headed)
            chrome_proc["proc"] = proc
            return proc

        with mock.patch.object(launcher, "find_browser", return_value=browser), mock.patch.object(
            launcher, "spawn_detached", side_effect=spawn
        ):
            launched = launcher.open_live_guide(url, ext, profile)
        self.assertTrue(launched.get("overlay"), launched)
        debug_port = int(launched["cdp_port"])

        def probe() -> dict:
            target = launcher.wait_for_page_target(debug_port, url, timeout=10)
            client = launcher.connect_cdp(str(target["webSocketDebuggerUrl"]))
            try:
                overlay = launcher._evaluate_value(client, "Boolean(window.__pobRuOverlay)")
                hosts = launcher._evaluate_value(client, "document.querySelectorAll('pob-ru-overlay-host').length")
                text = launcher._evaluate_value(client, "document.body && document.body.innerText")
                return {"overlay": overlay, "hosts": hosts, "text": text}
            finally:
                client.close()

        def wait_overlay() -> dict:
            deadline = time.monotonic() + 8
            last: dict = {}
            while time.monotonic() < deadline:
                try:
                    last = probe()
                except launcher.CdpError:
                    time.sleep(0.2)
                    continue
                if last.get("overlay") and last.get("hosts") == 1 and "привет мир." in str(last.get("text") or ""):
                    return last
                time.sleep(0.2)
            return last

        before = wait_overlay()
        self.assertTrue(before.get("overlay"), before)
        self.assertEqual(before.get("hosts"), 1, before)
        self.assertIn("привет мир.", str(before.get("text") or ""), before)
        target = launcher.wait_for_page_target(debug_port, url, timeout=5)
        client = launcher.connect_cdp(str(target["webSocketDebuggerUrl"]))
        try:
            client.call("Page.reload", {"ignoreCache": True})
        finally:
            client.close()
        after = wait_overlay()
        self.assertTrue(after.get("overlay"), after)
        self.assertEqual(after.get("hosts"), 1, after)
        self.assertIn("привет мир.", str(after.get("text") or ""), after)
        version = launcher._http_json(f"http://127.0.0.1:{debug_port}/json/version")
        browser_ws = launcher.connect_cdp(str(version["webSocketDebuggerUrl"]))
        try:
            browser_ws.call("Browser.close", {})
        except launcher.CdpError:
            pass
        finally:
            browser_ws.close()
        proc = chrome_proc.get("proc")
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and (
            launcher.cdp_endpoint_alive(debug_port) or launcher.watcher_alive(profile, debug_port)
        ):
            time.sleep(0.1)
        if launcher.cdp_endpoint_alive(debug_port) and proc is not None and proc.poll() is None:
            proc.terminate()
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and (
                launcher.cdp_endpoint_alive(debug_port) or launcher.watcher_alive(profile, debug_port)
            ):
                time.sleep(0.1)
        self.assertFalse(launcher.cdp_endpoint_alive(debug_port), "Chrome CDP must stop after Browser.close")
        self.assertFalse(launcher.watcher_alive(profile, debug_port), "watcher must exit after Chrome closes")
        if proc is not None:
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)


if __name__ == "__main__":
    unittest.main()
