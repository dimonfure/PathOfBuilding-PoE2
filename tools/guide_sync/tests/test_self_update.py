"""Tests for guide_sync.exe GitHub Release updates."""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.request import urlopen

PACKAGE = Path(__file__).resolve().parents[1]
REPO = PACKAGE.parents[1]
sys.path.insert(0, str(PACKAGE))

import self_update  # noqa: E402
from cli import main as cli_main  # noqa: E402


EXE_BYTES = b"MZ-fake-guide-sync-exe-v2"
OLD_BYTES = b"MZ-fake-guide-sync-exe-v1"
EXE_HASH = hashlib.sha256(EXE_BYTES).hexdigest()


class _Handler(BaseHTTPRequestHandler):
    routes: dict[str, tuple[int, bytes, str]] = {}

    def log_message(self, format: str, *args) -> None:  # noqa: A003
        return

    def do_GET(self) -> None:  # noqa: N802
        status, body, content_type = self.routes.get(self.path, (404, b"missing", "text/plain"))
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class SelfUpdateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        (self.root / "src" / "L10n").mkdir(parents=True)
        (self.root / "src" / "L10n" / "ru_exact.tsv").write_text("a\tb\n", encoding="utf-8")
        (self.root / "tools" / "guide_sync").mkdir(parents=True)
        self.dest = self.root / "tools" / "guide_sync" / "guide_sync.exe"
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        host, port = self.server.server_address
        self.base = f"http://{host}:{port}"
        self._old_latest = self_update.LATEST_URL
        self._old_releases = self_update.RELEASES_URL
        self_update.LATEST_URL = self.base + "/releases/latest"
        self_update.RELEASES_URL = self.base + "/releases"

    def tearDown(self) -> None:
        self_update.LATEST_URL = self._old_latest
        self_update.RELEASES_URL = self._old_releases
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def _serve(self, routes: dict[str, tuple[int, bytes, str]]) -> None:
        _Handler.routes = routes

    def _release_routes(self, sha_text: str | None = None, exe: bytes = EXE_BYTES) -> dict:
        sha_text = sha_text if sha_text is not None else f"{EXE_HASH}  guide_sync.exe\n"
        release = {
            "tag_name": "v0.28.1-ru",
            "assets": [
                {"name": "guide_sync.exe", "browser_download_url": self.base + "/guide_sync.exe"},
                {"name": "guide_sync.exe.sha256", "browser_download_url": self.base + "/guide_sync.exe.sha256"},
            ],
        }
        return {
            "/releases/latest": (200, json.dumps(release).encode(), "application/json"),
            "/releases": (200, json.dumps([release]).encode(), "application/json"),
            "/guide_sync.exe": (200, exe, "application/octet-stream"),
            "/guide_sync.exe.sha256": (200, sha_text.encode(), "text/plain"),
        }

    def test_parse_sha256_accepts_hash_and_filename(self) -> None:
        self.assertEqual(self_update.parse_sha256_text(EXE_HASH + "  guide_sync.exe\n"), EXE_HASH)
        self.assertIsNone(self_update.parse_sha256_text("not-a-hash"))

    def test_no_release_leaves_existing_exe(self) -> None:
        self.dest.write_bytes(OLD_BYTES)
        self._serve({
            "/releases/latest": (404, b"{}", "application/json"),
            "/releases": (200, b"[]", "application/json"),
        })
        result = self_update.apply_update(dest=self.dest, opener=urlopen)
        self.assertTrue(result["ok"])
        self.assertFalse(result["updated"])
        self.assertIn("no GitHub release", result["reason"])
        self.assertEqual(self.dest.read_bytes(), OLD_BYTES)

    def test_offline_does_not_raise(self) -> None:
        self.dest.write_bytes(OLD_BYTES)

        def boom(*_args, **_kwargs):
            raise OSError("network down")

        result = self_update.apply_update(dest=self.dest, opener=boom)
        self.assertTrue(result["ok"])
        self.assertFalse(result["updated"])
        self.assertIn("offline", result["reason"])
        self.assertEqual(self.dest.read_bytes(), OLD_BYTES)

    def test_matching_hash_skips_download(self) -> None:
        self.dest.write_bytes(EXE_BYTES)
        self._serve(self._release_routes())
        result = self_update.apply_update(dest=self.dest, opener=urlopen)
        self.assertTrue(result["ok"])
        self.assertFalse(result["available"])
        self.assertEqual(result["reason"], "already up to date")

    def test_mismatch_replaces_exe_and_keeps_backup(self) -> None:
        self.dest.write_bytes(OLD_BYTES)
        self._serve(self._release_routes())
        result = self_update.apply_update(dest=self.dest, opener=urlopen)
        self.assertTrue(result["ok"])
        self.assertTrue(result["updated"])
        self.assertEqual(self.dest.read_bytes(), EXE_BYTES)
        backup = self.dest.with_name("guide_sync.exe.bak")
        self.assertTrue(backup.is_file())
        self.assertEqual(backup.read_bytes(), OLD_BYTES)
        sidecar = self.dest.with_name("guide_sync.exe.sha256")
        self.assertIn(EXE_HASH, sidecar.read_text(encoding="utf-8"))

    def test_bad_hash_does_not_replace(self) -> None:
        self.dest.write_bytes(OLD_BYTES)
        self._serve(self._release_routes(sha_text=("0" * 64) + "  guide_sync.exe\n"))
        result = self_update.apply_update(dest=self.dest, opener=urlopen)
        self.assertFalse(result["ok"])
        self.assertIn("hash mismatch", result["reason"])
        self.assertEqual(self.dest.read_bytes(), OLD_BYTES)

    def test_missing_exe_is_installed(self) -> None:
        self._serve(self._release_routes())
        result = self_update.apply_update(dest=self.dest, opener=urlopen)
        self.assertTrue(result["updated"])
        self.assertEqual(self.dest.read_bytes(), EXE_BYTES)

    def test_check_only_does_not_write(self) -> None:
        self.dest.write_bytes(OLD_BYTES)
        self._serve(self._release_routes())
        result = self_update.apply_update(dest=self.dest, opener=urlopen, check_only=True)
        self.assertTrue(result["available"])
        self.assertEqual(self.dest.read_bytes(), OLD_BYTES)

    def test_cli_check_prints_json(self) -> None:
        self.dest.write_bytes(OLD_BYTES)
        self._serve({
            "/releases/latest": (404, b"{}", "application/json"),
            "/releases": (200, b"[]", "application/json"),
        })
        code = cli_main(["--root", str(self.root), "self-update", "--check"])
        self.assertEqual(code, 0)

    def test_lua_cli_update_downloads_exe_as_binary(self) -> None:
        lua = (REPO / "src" / "Modules" / "GuideSync.lua").read_text(encoding="utf-8")
        start = lua.index("local function downloadBinaryFile")
        maybe = lua.index("function GuideSync.MaybeUpdateCli")
        body = lua[start:]
        download = lua[start:maybe]
        update = lua[maybe:]
        self.assertIn('io.open(tmp, "wb")', download)
        self.assertIn("curl.OPT_FOLLOWLOCATION, 1", download)
        self.assertIn("curl.OPT_IPRESOLVE, connectionProtocol", download)
        self.assertIn("file:close()", download)
        self.assertIn("downloadBinaryFile(exeAsset.browser_download_url, tmp", update)
        self.assertIn("GuideSync.ReadFile(tmp)", update)
        self.assertIn("sha2.sha256(exeBody) ~= remoteHash", update)
        self.assertNotIn("launch:DownloadPage(exeAsset.browser_download_url", lua)
        self.assertIn("return true, \"\"", download)
        self.assertNotIn("return true, exeBody", body)
        launch = (REPO / "src" / "Launch.lua").read_text(encoding="utf-8")
        error_fn = launch[launch.index("function launch:OnSubError"):launch.index("function launch:OnSubFinished")]
        self.assertIn('type == "CUSTOM"', error_fn)
        self.assertIn("callback, false, errMsg", error_fn)


if __name__ == "__main__":
    unittest.main()
