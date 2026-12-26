"""Find a Chromium-based browser and open a live guide with the overlay via CDP."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import select
import shutil
import socket
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Any

BROWSER_ENV = "GUIDE_SYNC_BROWSER"
CDP_PORT_FILE = "cdp_port.txt"
CDP_WATCH_FILE = "cdp_watch.json"
CDP_WAIT_SECONDS = 10.0
CDP_WATCH_READY_SECONDS = 20.0
CDP_POLL_SECONDS = 0.1
CDP_WATCH_POLL_SECONDS = 0.2
CDP_WATCH_DEAD_MISSES = 3
CDP_HTTP_TIMEOUT = 3.0
CDP_SOCKET_TIMEOUT = 60.0
WINDOWS_STILL_ACTIVE = 259
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
OVERLAY_SCRIPTS = ("glossary_data.js", "translations_data.js", "content.js")
DATA_ASSIGN_RE = re.compile(r"^(globalThis\.__POB_RU_(?:GLOSSARY|TRANSLATIONS)\s*=\s*)")
OPCODE_CONTINUATION = 0x0
OPCODE_TEXT = 0x1
OPCODE_BINARY = 0x2
OPCODE_CLOSE = 0x8
OPCODE_PING = 0x9
OPCODE_PONG = 0xA


@dataclass(frozen=True)
class Browser:
    path: str
    kind: str  # "edge", "chromium" or "chrome"


class CdpError(RuntimeError):
    pass


def _kind_from_path(path: str) -> str:
    name = Path(path).name.lower()
    if "edge" in name:
        return "edge"
    if "chromium" in name:
        return "chromium"
    return "chrome"


def _windows_candidates() -> list[tuple[Path, str]]:
    roots = {
        "pf86": os.environ.get("ProgramFiles(x86)") or r"C:\Program Files (x86)",
        "pf": os.environ.get("ProgramFiles") or r"C:\Program Files",
        "local": os.environ.get("LOCALAPPDATA") or "",
    }
    found: list[tuple[Path, str]] = []
    for base in ("pf86", "pf", "local"):
        if roots[base]:
            found.append((Path(roots[base]) / "Microsoft" / "Edge" / "Application" / "msedge.exe", "edge"))
    for base in ("local", "pf", "pf86"):
        if roots[base]:
            found.append((Path(roots[base]) / "Chromium" / "Application" / "chrome.exe", "chromium"))
    for base in ("pf", "pf86", "local"):
        if roots[base]:
            found.append((Path(roots[base]) / "Google" / "Chrome" / "Application" / "chrome.exe", "chrome"))
    return found


def _windows_app_path(exe: str) -> str | None:
    try:
        import winreg
    except ImportError:
        return None
    key_path = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe}"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, key_path) as key:
                value, _kind = winreg.QueryValueEx(key, None)
        except OSError:
            continue
        if value and Path(value).is_file():
            return str(value)
    return None


def find_browser() -> Browser | None:
    """Prefer Edge (ships with Windows 11), then Chromium, then Google Chrome."""
    override = os.environ.get(BROWSER_ENV)
    if override and Path(override).is_file():
        return Browser(override, _kind_from_path(override))
    if sys.platform.startswith("win"):
        for path, kind in _windows_candidates():
            if path.is_file():
                return Browser(str(path), kind)
        for exe, kind in (("msedge.exe", "edge"), ("chrome.exe", "chrome")):
            found = _windows_app_path(exe)
            if found:
                return Browser(found, kind)
        return None
    if sys.platform == "darwin":
        for path, kind in (
            ("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge", "edge"),
            ("/Applications/Chromium.app/Contents/MacOS/Chromium", "chromium"),
            ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "chrome"),
        ):
            if Path(path).is_file():
                return Browser(path, kind)
        return None
    for name, kind in (
        ("microsoft-edge", "edge"),
        ("microsoft-edge-stable", "edge"),
        ("chromium", "chromium"),
        ("chromium-browser", "chromium"),
        ("google-chrome", "chrome"),
        ("google-chrome-stable", "chrome"),
    ):
        found = shutil.which(name)
        if found:
            return Browser(found, kind)
    return None


def browser_command(browser: Browser, url: str, profile_dir: Path, debug_port: int) -> list[str]:
    """Launch flags for a detached browser with a local CDP port. Extensions are not loaded."""
    return [
        browser.path,
        f"--user-data-dir={profile_dir}",
        f"--remote-debugging-port={debug_port}",
        "--remote-debugging-address=127.0.0.1",
        "--remote-allow-origins=*",
        "--no-first-run",
        "--no-default-browser-check",
        f"--app={url}",
    ]


def spawn_detached(command: list[str]) -> subprocess.Popen:
    """Start the browser without inheriting PoB's pipes, so guide_sync exits at once."""
    kwargs: dict = {
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if sys.platform.startswith("win"):
        kwargs["creationflags"] = (
            getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        )
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(command, **kwargs)


def free_local_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        return int(sock.getsockname()[1])


def cdp_port_path(profile_dir: Path) -> Path:
    return profile_dir / CDP_PORT_FILE


def read_saved_cdp_port(profile_dir: Path) -> int | None:
    path = cdp_port_path(profile_dir)
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    if not text.isdigit():
        return None
    port = int(text)
    if 1 <= port <= 65535:
        return port
    return None


def save_cdp_port(profile_dir: Path, port: int) -> None:
    profile_dir.mkdir(parents=True, exist_ok=True)
    path = cdp_port_path(profile_dir)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(str(port) + "\n", encoding="utf-8")
    tmp.replace(path)


def encode_ws_frame(
    payload: bytes,
    *,
    opcode: int = OPCODE_TEXT,
    fin: bool = True,
    mask_key: bytes | None = None,
) -> bytes:
    """Build one client WebSocket frame (RFC 6455). Clients must mask."""
    if mask_key is None:
        mask_key = os.urandom(4)
    if len(mask_key) != 4:
        raise ValueError("WebSocket mask key must be 4 bytes")
    header = bytearray()
    header.append((0x80 if fin else 0x00) | (opcode & 0x0F))
    length = len(payload)
    if length < 126:
        header.append(0x80 | length)
    elif length < 65536:
        header.append(0x80 | 126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(0x80 | 127)
        header.extend(struct.pack("!Q", length))
    header.extend(mask_key)
    return bytes(header) + mask_ws_payload(payload, mask_key)


def mask_ws_payload(payload: bytes, mask_key: bytes) -> bytes:
    """XOR a WebSocket payload; int XOR keeps multi-megabyte glossary frames practical."""
    if not payload:
        return b""
    repeated = (mask_key * ((len(payload) + 3) // 4))[: len(payload)]
    return (int.from_bytes(payload, "little") ^ int.from_bytes(repeated, "little")).to_bytes(len(payload), "little")


def decode_ws_frame(buffer: bytes) -> tuple[tuple[int, bool, bytes] | None, bytes]:
    """Parse one frame from buffer. Returns ((opcode, fin, payload) or None, remainder)."""
    if len(buffer) < 2:
        return None, buffer
    first, second = buffer[0], buffer[1]
    fin = bool(first & 0x80)
    opcode = first & 0x0F
    masked = bool(second & 0x80)
    length = second & 0x7F
    offset = 2
    if length == 126:
        if len(buffer) < 4:
            return None, buffer
        length = struct.unpack("!H", buffer[2:4])[0]
        offset = 4
    elif length == 127:
        if len(buffer) < 10:
            return None, buffer
        length = struct.unpack("!Q", buffer[2:10])[0]
        offset = 10
    mask_key = b""
    if masked:
        if len(buffer) < offset + 4:
            return None, buffer
        mask_key = buffer[offset : offset + 4]
        offset += 4
    if len(buffer) < offset + length:
        return None, buffer
    payload = buffer[offset : offset + length]
    if masked:
        payload = mask_ws_payload(payload, mask_key)
    return (opcode, fin, payload), buffer[offset + length :]


def decode_ws_message(frames: list[tuple[int, bool, bytes]]) -> tuple[int, bytes]:
    """Join a data message that may be split across continuation frames."""
    if not frames:
        raise CdpError("empty WebSocket message")
    opcode, fin, payload = frames[0]
    if opcode in (OPCODE_CLOSE, OPCODE_PING, OPCODE_PONG):
        if not fin:
            raise CdpError("fragmented WebSocket control frame")
        return opcode, payload
    parts = [payload]
    if fin:
        return opcode, payload
    for next_opcode, next_fin, next_payload in frames[1:]:
        if next_opcode != OPCODE_CONTINUATION:
            raise CdpError("expected WebSocket continuation frame")
        parts.append(next_payload)
        if next_fin:
            return opcode, b"".join(parts)
    raise CdpError("incomplete fragmented WebSocket message")


def _read_http_headers(sock: socket.socket) -> bytes:
    data = b""
    while b"\r\n\r\n" not in data:
        chunk = sock.recv(4096)
        if not chunk:
            raise CdpError("CDP WebSocket handshake closed")
        data += chunk
        if len(data) > 65536:
            raise CdpError("CDP WebSocket handshake is too large")
    return data


class CdpSocket:
    """Minimal CDP JSON-RPC client over a stdlib WebSocket."""

    def __init__(self, sock: socket.socket) -> None:
        self.sock = sock
        self._buf = bytearray()
        self._next_id = 1

    def close(self) -> None:
        try:
            self.sock.sendall(encode_ws_frame(b"", opcode=OPCODE_CLOSE))
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass

    def _read_frame(self) -> tuple[int, bool, bytes]:
        while True:
            parsed, rest = decode_ws_frame(self._buf)
            if parsed is not None:
                self._buf = bytearray(rest)
                return parsed
            try:
                chunk = self.sock.recv(65536)
            except TimeoutError as exc:
                raise CdpError("CDP WebSocket timed out") from exc
            if not chunk:
                raise CdpError("CDP WebSocket closed")
            self._buf += chunk

    def pump(self) -> None:
        """Read one pending WebSocket message so Chrome pings stay answered."""
        opcode, _payload = self.recv_message()
        if opcode == OPCODE_CLOSE:
            raise CdpError("CDP WebSocket closed")

    def recv_message(self) -> tuple[int, bytes]:
        frames: list[tuple[int, bool, bytes]] = []
        while True:
            opcode, fin, payload = self._read_frame()
            if opcode == OPCODE_PING:
                self.sock.sendall(encode_ws_frame(payload, opcode=OPCODE_PONG))
                continue
            if opcode == OPCODE_PONG:
                continue
            if opcode == OPCODE_CLOSE:
                return OPCODE_CLOSE, payload
            frames.append((opcode, fin, payload))
            if frames[0][1] or fin:
                return decode_ws_message(frames)

    def send_json(self, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.sock.sendall(encode_ws_frame(raw, opcode=OPCODE_TEXT))

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        msg_id = self._next_id
        self._next_id += 1
        request: dict[str, Any] = {"id": msg_id, "method": method}
        if params is not None:
            request["params"] = params
        self.send_json(request)
        deadline = time.monotonic() + CDP_SOCKET_TIMEOUT
        while True:
            if time.monotonic() > deadline:
                raise CdpError(f"CDP {method} timed out")
            try:
                opcode, payload = self.recv_message()
            except TimeoutError as exc:
                raise CdpError(f"CDP {method} timed out") from exc
            if opcode == OPCODE_CLOSE:
                raise CdpError(f"CDP WebSocket closed during {method}")
            if opcode != OPCODE_TEXT:
                continue
            try:
                message = json.loads(payload.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise CdpError(f"CDP returned a non-JSON message for {method}") from exc
            if not isinstance(message, dict) or message.get("id") != msg_id:
                continue
            if message.get("error"):
                raise CdpError(f"CDP {method} failed: {message['error']}")
            result = message.get("result")
            return result if isinstance(result, dict) else {}


def connect_cdp(ws_url: str) -> CdpSocket:
    parsed = urllib.parse.urlparse(ws_url)
    if parsed.scheme not in ("ws", "wss") or not parsed.hostname:
        raise CdpError(f"invalid CDP WebSocket URL: {ws_url}")
    host = parsed.hostname
    port = parsed.port or (443 if parsed.scheme == "wss" else 80)
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query
    key = base64.b64encode(os.urandom(16)).decode("ascii")
    sock = socket.create_connection((host, port), timeout=CDP_SOCKET_TIMEOUT)
    sock.settimeout(CDP_SOCKET_TIMEOUT)
    request = (
        f"GET {path} HTTP/1.1\r\n"
        f"Host: {host}:{port}\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        f"Sec-WebSocket-Key: {key}\r\n"
        "Sec-WebSocket-Version: 13\r\n"
        "\r\n"
    )
    try:
        sock.sendall(request.encode("ascii"))
        raw = _read_http_headers(sock)
        header_text, _, rest = raw.partition(b"\r\n\r\n")
        status_line = header_text.split(b"\r\n", 1)[0].decode("latin1", "replace")
        if "101" not in status_line:
            raise CdpError(f"CDP WebSocket handshake failed: {status_line}")
        accept = None
        for line in header_text.decode("latin1", "replace").split("\r\n")[1:]:
            name, _, value = line.partition(":")
            if name.strip().lower() == "sec-websocket-accept":
                accept = value.strip()
                break
        expected = base64.b64encode(hashlib.sha1((key + WS_GUID).encode("ascii")).digest()).decode("ascii")
        if accept != expected:
            raise CdpError("CDP WebSocket accept key mismatch")
        client = CdpSocket(sock)
        client._buf = bytearray(rest)
        return client
    except Exception:
        sock.close()
        raise


_NO_PROXY_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _http_json(url: str, *, method: str = "GET", timeout: float = CDP_HTTP_TIMEOUT) -> Any:
    request = urllib.request.Request(url, method=method)
    try:
        with _NO_PROXY_OPENER.open(request, timeout=timeout) as response:
            raw = response.read()
    except urllib.error.HTTPError as exc:
        raise CdpError(f"CDP HTTP {exc.code} for {url}") from exc
    except urllib.error.URLError as exc:
        raise CdpError(f"CDP HTTP failed for {url}: {exc.reason}") from exc
    except TimeoutError as exc:
        raise CdpError(f"CDP HTTP timed out for {url}") from exc
    if not raw:
        return None
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CdpError(f"CDP HTTP returned non-JSON for {url}") from exc


def cdp_endpoint_alive(port: int) -> bool:
    try:
        payload = _http_json(f"http://127.0.0.1:{port}/json/version")
    except CdpError:
        return False
    return isinstance(payload, dict) and bool(payload.get("webSocketDebuggerUrl") or payload.get("Browser"))


def list_cdp_targets(port: int) -> list[dict[str, Any]]:
    payload = _http_json(f"http://127.0.0.1:{port}/json/list")
    if not isinstance(payload, list):
        raise CdpError("CDP /json/list did not return a list")
    return [item for item in payload if isinstance(item, dict)]


def _page_targets(targets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    pages = []
    for item in targets:
        kind = str(item.get("type") or "")
        if kind and kind != "page":
            continue
        if item.get("webSocketDebuggerUrl"):
            pages.append(item)
    return pages


def _url_matches(target_url: str, wanted: str) -> bool:
    if not target_url or target_url.startswith(("about:", "chrome:", "edge:", "devtools:")):
        return False
    left = urllib.parse.urlparse(target_url)
    right = urllib.parse.urlparse(wanted)
    if left.scheme not in ("http", "https") or right.scheme not in ("http", "https"):
        return False
    left_path = left.path.rstrip("/") or "/"
    right_path = right.path.rstrip("/") or "/"
    return left.scheme == right.scheme and left.netloc.lower() == right.netloc.lower() and left_path == right_path


def wait_for_page_target(port: int, url: str, *, timeout: float = CDP_WAIT_SECONDS) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    last_error = "no page target"
    while time.monotonic() < deadline:
        try:
            pages = _page_targets(list_cdp_targets(port))
        except CdpError as exc:
            last_error = str(exc)
            time.sleep(CDP_POLL_SECONDS)
            continue
        for page in pages:
            if _url_matches(str(page.get("url") or ""), url):
                return page
        time.sleep(CDP_POLL_SECONDS)
    raise CdpError(f"CDP page target for the guide URL did not appear within {timeout:.0f}s ({last_error})")


def open_cdp_tab(port: int, url: str) -> dict[str, Any]:
    encoded = urllib.parse.quote(url, safe="")
    endpoint = f"http://127.0.0.1:{port}/json/new?{encoded}"
    last_error = "json/new failed"
    for method in ("PUT", "GET"):
        try:
            payload = _http_json(endpoint, method=method)
        except CdpError as exc:
            last_error = str(exc)
            continue
        if isinstance(payload, dict) and payload.get("webSocketDebuggerUrl"):
            return payload
        last_error = f"{method} /json/new returned no target"
    version = _http_json(f"http://127.0.0.1:{port}/json/version")
    if not isinstance(version, dict) or not version.get("webSocketDebuggerUrl"):
        raise CdpError(f"cannot open a new CDP tab: {last_error}")
    client = connect_cdp(str(version["webSocketDebuggerUrl"]))
    try:
        created = client.call("Target.createTarget", {"url": url})
    finally:
        client.close()
    target_id = str(created.get("targetId") or "")
    if not target_id:
        raise CdpError("Target.createTarget returned no targetId")
    deadline = time.monotonic() + CDP_WAIT_SECONDS
    while time.monotonic() < deadline:
        for page in _page_targets(list_cdp_targets(port)):
            if str(page.get("id") or "") == target_id and page.get("webSocketDebuggerUrl"):
                return page
        time.sleep(CDP_POLL_SECONDS)
    raise CdpError("new CDP tab did not appear in /json/list")


def load_overlay_scripts(ext_dir: Path) -> list[tuple[str, str]]:
    scripts: list[tuple[str, str]] = []
    for name in OVERLAY_SCRIPTS:
        path = ext_dir / name
        if not path.is_file():
            raise CdpError(f"overlay script is missing: {path}")
        scripts.append((name, path.read_text(encoding="utf-8")))
    return scripts


def script_for_new_document(name: str, source: str) -> str:
    """Chrome hangs compiling a multi-megabyte object literal in addScript; JSON.parse is fast."""
    match = DATA_ASSIGN_RE.match(source)
    if not match:
        return source
    payload = source[match.end() :].strip()
    if payload.endswith(";"):
        payload = payload[:-1].strip()
    try:
        json.loads(payload)
    except json.JSONDecodeError as exc:
        raise CdpError(f"{name} is not a JSON assignment: {exc}") from exc
    return match.group(1) + "JSON.parse(" + json.dumps(payload) + ");\n"


def combined_new_document_script(scripts: list[tuple[str, str]]) -> str:
    return "\n".join(script_for_new_document(name, source) for name, source in scripts)


def _evaluate_value(client: CdpSocket, expression: str) -> Any:
    result = client.call("Runtime.evaluate", {"expression": expression, "returnByValue": True})
    if result.get("exceptionDetails"):
        raise CdpError(f"Runtime.evaluate failed: {result['exceptionDetails']}")
    payload = result.get("result")
    if isinstance(payload, dict):
        return payload.get("value")
    return None


def wait_until_guide_document(client: CdpSocket, url: str, *, timeout: float = CDP_WAIT_SECONDS) -> None:
    deadline = time.monotonic() + timeout
    last_href = ""
    while time.monotonic() < deadline:
        href = _evaluate_value(client, "location.href")
        last_href = str(href or "")
        if _url_matches(last_href, url):
            return
        time.sleep(CDP_POLL_SECONDS)
    raise CdpError(f"guide document did not reach {url} (last location.href={last_href!r})")


def inject_overlay_on_client(client: CdpSocket, ext_dir: Path, url: str) -> str:
    """Register addScript and run the overlay on the current document. Caller keeps the socket."""
    scripts = load_overlay_scripts(ext_dir)
    combined = combined_new_document_script(scripts)
    client.call("Page.enable", {})
    wait_until_guide_document(client, url)
    added = client.call("Page.addScriptToEvaluateOnNewDocument", {"source": combined})
    identifier = str(added.get("identifier") or "")
    if not identifier:
        raise CdpError("Page.addScriptToEvaluateOnNewDocument returned no identifier")
    for name, source in scripts:
        result = client.call(
            "Runtime.evaluate",
            {"expression": source, "returnByValue": False, "awaitPromise": False},
        )
        if result.get("exceptionDetails"):
            raise CdpError(f"Runtime.evaluate failed for {name}: {result['exceptionDetails']}")
    if not _evaluate_value(client, "Boolean(window.__pobRuOverlay)"):
        raise CdpError("overlay script ran, but window.__pobRuOverlay is missing")
    return identifier


def inject_overlay(ws_url: str, ext_dir: Path, url: str) -> None:
    client = connect_cdp(ws_url)
    try:
        inject_overlay_on_client(client, ext_dir, url)
    finally:
        client.close()


def _inject_target(target: dict[str, Any], ext_dir: Path, url: str) -> None:
    ws_url = str(target.get("webSocketDebuggerUrl") or "")
    if not ws_url:
        raise CdpError("CDP target has no webSocketDebuggerUrl")
    inject_overlay(ws_url, ext_dir, url)


def overlay_scripts_stamp(ext_dir: Path) -> str:
    digest = hashlib.sha1()
    for name in OVERLAY_SCRIPTS:
        path = ext_dir / name
        digest.update(path.read_bytes())
    return digest.hexdigest()


def watch_status_path(profile_dir: Path) -> Path:
    return profile_dir / CDP_WATCH_FILE


def write_watch_status(profile_dir: Path, payload: dict[str, Any]) -> None:
    profile_dir.mkdir(parents=True, exist_ok=True)
    path = watch_status_path(profile_dir)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def read_watch_status(profile_dir: Path) -> dict[str, Any]:
    path = watch_status_path(profile_dir)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def process_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if sys.platform.startswith("win"):
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return False
        exit_code = ctypes.c_ulong()
        ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
        kernel32.CloseHandle(handle)
        return bool(ok) and int(exit_code.value) == WINDOWS_STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
        state = stat.rsplit(")", 1)[-1].split()[0]
        if state == "Z":
            return False
    except OSError:
        pass
    return True


def watcher_alive(profile_dir: Path, port: int | None = None) -> bool:
    status = read_watch_status(profile_dir)
    try:
        pid = int(status.get("pid") or 0)
        saved_port = int(status.get("port") or 0)
    except (TypeError, ValueError):
        return False
    if not process_alive(pid):
        return False
    if port is not None and saved_port != port:
        return False
    return True


def watcher_command(profile_dir: Path, ext_dir: Path, port: int) -> list[str]:
    if getattr(sys, "frozen", False):
        command = [sys.executable]
    else:
        command = [sys.executable, str(Path(__file__).resolve().parent / "__main__.py")]
    command.extend(
        [
            "cdp-watch",
            "--profile-dir",
            str(profile_dir),
            "--ext-dir",
            str(ext_dir),
            "--port",
            str(int(port)),
        ]
    )
    return command


def spawn_watcher(command: list[str]) -> subprocess.Popen:
    return spawn_detached(command)


def _http_page_url(url: str) -> bool:
    return url.startswith(("http://", "https://"))


def _pump_held(held: dict[str, CdpSocket], timeout: float) -> None:
    if not held:
        time.sleep(timeout)
        return
    sockets = [client.sock for client in held.values()]
    try:
        readable, _, _ = select.select(sockets, [], [], timeout)
    except (OSError, ValueError):
        readable = []
    by_sock = {client.sock: target_id for target_id, client in held.items()}
    dead: list[str] = []
    for sock in readable:
        target_id = by_sock.get(sock)
        if not target_id:
            continue
        client = held.get(target_id)
        if client is None:
            continue
        try:
            client.pump()
        except (CdpError, OSError, TimeoutError):
            dead.append(target_id)
    for target_id in dead:
        client = held.pop(target_id, None)
        if client is not None:
            client.close()


def run_cdp_watch(profile_dir: Path, ext_dir: Path, port: int) -> int:
    """Hold CDP sessions so addScript survives reloads until this browser profile exits."""
    profile_dir = Path(profile_dir)
    ext_dir = Path(ext_dir)
    held: dict[str, CdpSocket] = {}
    injected_stamp = ""
    dead_misses = 0
    write_watch_status(
        profile_dir,
        {"pid": os.getpid(), "port": int(port), "overlay": False, "targets": {}, "running": True},
    )
    try:
        while True:
            if cdp_endpoint_alive(port):
                dead_misses = 0
            else:
                dead_misses += 1
                if dead_misses >= CDP_WATCH_DEAD_MISSES:
                    break
                _pump_held(held, CDP_WATCH_POLL_SECONDS)
                continue
            try:
                stamp = overlay_scripts_stamp(ext_dir)
            except OSError as exc:
                write_watch_status(
                    profile_dir,
                    {
                        "pid": os.getpid(),
                        "port": int(port),
                        "overlay": False,
                        "targets": {},
                        "running": True,
                        "error": f"overlay scripts unreadable: {exc}",
                    },
                )
                _pump_held(held, CDP_WATCH_POLL_SECONDS)
                continue
            refresh = stamp != injected_stamp
            try:
                pages = _page_targets(list_cdp_targets(port))
            except CdpError:
                _pump_held(held, CDP_WATCH_POLL_SECONDS)
                continue
            live_ids = {str(page.get("id") or "") for page in pages if page.get("id")}
            targets_status: dict[str, Any] = {}
            for page in pages:
                target_id = str(page.get("id") or "")
                url = str(page.get("url") or "")
                ws_url = str(page.get("webSocketDebuggerUrl") or "")
                if not target_id or not ws_url or not _http_page_url(url):
                    continue
                client = held.get(target_id)
                if client is not None and not refresh:
                    try:
                        if _evaluate_value(client, "Boolean(window.__pobRuOverlay)"):
                            targets_status[target_id] = {"overlay": True, "url": url}
                            continue
                        inject_overlay_on_client(client, ext_dir, url)
                        targets_status[target_id] = {"overlay": True, "url": url}
                        continue
                    except (CdpError, OSError, TimeoutError) as exc:
                        client.close()
                        held.pop(target_id, None)
                        targets_status[target_id] = {"overlay": False, "url": url, "error": str(exc)}
                if client is not None and refresh:
                    try:
                        inject_overlay_on_client(client, ext_dir, url)
                        targets_status[target_id] = {"overlay": True, "url": url}
                        continue
                    except (CdpError, OSError, TimeoutError) as exc:
                        client.close()
                        held.pop(target_id, None)
                        targets_status[target_id] = {"overlay": False, "url": url, "error": str(exc)}
                try:
                    client = connect_cdp(ws_url)
                    inject_overlay_on_client(client, ext_dir, url)
                    held[target_id] = client
                    targets_status[target_id] = {"overlay": True, "url": url}
                except (CdpError, OSError, TimeoutError) as exc:
                    if client is not None:
                        try:
                            client.close()
                        except OSError:
                            pass
                    held.pop(target_id, None)
                    targets_status[target_id] = {"overlay": False, "url": url, "error": str(exc)}
            for target_id in list(held):
                if target_id not in live_ids:
                    held.pop(target_id).close()
            injected_stamp = stamp
            write_watch_status(
                profile_dir,
                {
                    "pid": os.getpid(),
                    "port": int(port),
                    "overlay": any(item.get("overlay") for item in targets_status.values()),
                    "targets": targets_status,
                    "running": True,
                },
            )
            _pump_held(held, CDP_WATCH_POLL_SECONDS)
        return 0
    finally:
        for client in held.values():
            client.close()
        write_watch_status(
            profile_dir,
            {"pid": os.getpid(), "port": int(port), "overlay": False, "targets": {}, "running": False},
        )


def wait_for_watcher_overlay(profile_dir: Path, target_id: str, *, timeout: float = CDP_WATCH_READY_SECONDS) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = read_watch_status(profile_dir)
        try:
            pid = int(status.get("pid") or 0)
        except (TypeError, ValueError):
            pid = 0
        if process_alive(pid):
            targets = status.get("targets") if isinstance(status.get("targets"), dict) else {}
            info = targets.get(target_id) if isinstance(targets, dict) else None
            if isinstance(info, dict) and info.get("overlay"):
                return True
            if not target_id:
                return False
        time.sleep(CDP_POLL_SECONDS)
    return False


def ensure_cdp_watcher(profile_dir: Path, ext_dir: Path, port: int) -> int:
    if watcher_alive(profile_dir, port) and cdp_endpoint_alive(port):
        try:
            return int(read_watch_status(profile_dir).get("pid") or 0)
        except (TypeError, ValueError):
            pass
    spawn_watcher(watcher_command(profile_dir, ext_dir, port))
    deadline = time.monotonic() + CDP_WAIT_SECONDS
    while time.monotonic() < deadline:
        if watcher_alive(profile_dir, port):
            try:
                return int(read_watch_status(profile_dir).get("pid") or 0)
            except (TypeError, ValueError):
                return 0
        time.sleep(CDP_POLL_SECONDS)
    raise CdpError("CDP watcher did not start")


def open_live_guide(url: str, ext_dir: Path, profile_dir: Path) -> dict:
    browser = find_browser()
    if browser is None:
        webbrowser.open(url)
        return {
            "overlay": False,
            "browser": None,
            "warning": "Microsoft Edge, Chromium or Google Chrome not found; opened without translation",
        }
    if not url.startswith(("http://", "https://")):
        raise CdpError("live guide URL must be http or https")
    profile_dir.mkdir(parents=True, exist_ok=True)
    saved = read_saved_cdp_port(profile_dir)
    reused = False
    port = saved if saved and cdp_endpoint_alive(saved) else None
    if port is not None:
        reused = True
        target = open_cdp_tab(port, url)
    else:
        port = free_local_port()
        save_cdp_port(profile_dir, port)
        spawn_detached(browser_command(browser, url, profile_dir, port))
        target = wait_for_page_target(port, url)
    target_id = str(target.get("id") or "")
    if not target_id:
        return {
            "overlay": False,
            "overlay_method": "cdp",
            "browser": browser.path,
            "browser_kind": browser.kind,
            "cdp_port": port,
            "reused_browser": reused,
            "warning": "guide opened, but overlay inject failed: CDP target has no id",
        }
    try:
        watcher_pid = ensure_cdp_watcher(profile_dir, ext_dir, port)
        if not wait_for_watcher_overlay(profile_dir, target_id):
            status = read_watch_status(profile_dir)
            detail = ""
            targets = status.get("targets") if isinstance(status.get("targets"), dict) else {}
            info = targets.get(target_id) if isinstance(targets, dict) else None
            if isinstance(info, dict) and info.get("error"):
                detail = f": {info['error']}"
            raise CdpError(f"overlay watcher did not confirm inject{detail}")
    except (CdpError, OSError) as exc:
        return {
            "overlay": False,
            "overlay_method": "cdp",
            "browser": browser.path,
            "browser_kind": browser.kind,
            "cdp_port": port,
            "reused_browser": reused,
            "warning": f"guide opened, but overlay inject failed: {exc}",
        }
    return {
        "overlay": True,
        "overlay_method": "cdp",
        "browser": browser.path,
        "browser_kind": browser.kind,
        "cdp_port": port,
        "reused_browser": reused,
        "watcher_pid": watcher_pid,
    }
