"""Ollama lifecycle for pre-translation: optional autostart and a guaranteed VRAM unload."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable
from urllib.parse import urlsplit, urlunsplit

OLLAMA_PORT = 11434
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}
START_TIMEOUT = 30.0

Log = Callable[[str], None]


def api_root(base_url: str) -> str:
    """Turn an OpenAI-compatible base URL such as http://host:11434/v1 into http://host:11434."""
    parts = urlsplit((base_url or "").strip() or f"http://localhost:{OLLAMA_PORT}/v1")
    path = parts.path.rstrip("/")
    for suffix in ("/v1", "/api"):
        if path.endswith(suffix):
            path = path[: -len(suffix)]
    return urlunsplit((parts.scheme or "http", parts.netloc, path, "", "")).rstrip("/")


def is_local(base_url: str) -> bool:
    return (urlsplit(base_url or "").hostname or "").lower() in LOCAL_HOSTS


def looks_like_ollama(base_url: str, provider: str | None = None) -> bool:
    if provider:
        return provider.strip().lower() == "ollama"
    parts = urlsplit(base_url or "")
    return parts.port == OLLAMA_PORT or is_local(base_url)


def find_ollama() -> str | None:
    found = shutil.which("ollama")
    if found:
        return found
    if sys.platform.startswith("win"):
        local = os.environ.get("LOCALAPPDATA")
        candidates = []
        if local:
            candidates.append(Path(local) / "Programs" / "Ollama" / "ollama.exe")
        for env in ("ProgramFiles", "ProgramW6432"):
            base = os.environ.get(env)
            if base:
                candidates.append(Path(base) / "Ollama" / "ollama.exe")
        for path in candidates:
            if path.is_file():
                return str(path)
    return None


class OllamaSession:
    """Tracks Ollama use during one sync so the model always leaves VRAM afterwards."""

    def __init__(
        self,
        base_url: str,
        model: str,
        *,
        provider: str | None = None,
        timeout: float = 10.0,
        autostart: bool = True,
        log: Log | None = None,
    ) -> None:
        self.base_url = base_url
        self.model = model
        self.root = api_root(base_url)
        self.enabled = looks_like_ollama(base_url, provider)
        self.timeout = max(1.0, min(float(timeout or 10.0), 10.0))
        self.autostart = autostart and self.enabled and is_local(base_url) and urlsplit(base_url).port == OLLAMA_PORT
        self.log = log or (lambda _msg: None)
        self.used = False
        self.process: subprocess.Popen | None = None
        self._checked = False
        self.closed = False

    def ensure(self) -> None:
        """Call before every request. Starts `ollama serve` once if it is local and not running."""
        self.used = True
        if self._checked:
            return
        self._checked = True
        if not self.autostart or self.ping():
            return
        exe = find_ollama()
        if not exe:
            return
        self.log("starting ollama serve")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform.startswith("win") else 0
        try:
            self.process = subprocess.Popen(
                [exe, "serve"],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=flags,
            )
        except OSError as exc:
            self.log(f"could not start ollama: {exc}")
            self.process = None
            return
        deadline = time.monotonic() + START_TIMEOUT
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                self.process = None
                return
            if self.ping():
                return
            time.sleep(0.5)

    def ping(self) -> bool:
        try:
            with urllib.request.urlopen(self.root + "/api/tags", timeout=2) as resp:
                return 200 <= resp.status < 300
        except (urllib.error.URLError, OSError, ValueError):
            return False

    def unload(self) -> bool:
        """Ask Ollama to drop the model from VRAM right now (keep_alive: 0)."""
        if not self.enabled or not self.model:
            return False
        body = json.dumps({"model": self.model, "keep_alive": 0}).encode("utf-8")
        req = urllib.request.Request(
            self.root + "/api/generate",
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                resp.read()
                return 200 <= resp.status < 300
        except (urllib.error.URLError, OSError, ValueError):
            return False

    def stop_owned(self) -> None:
        proc = self.process
        self.process = None
        if proc is None or proc.poll() is not None:
            return
        self.log("stopping ollama serve started by guide_sync")
        if sys.platform.startswith("win"):
            # terminate() would leave `ollama runner` children holding VRAM on Windows.
            try:
                subprocess.run(
                    ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                    timeout=15,
                    check=False,
                )
            except (OSError, subprocess.TimeoutExpired):
                pass
        try:
            proc.terminate()
            proc.wait(timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            try:
                proc.kill()
                proc.wait(timeout=5)
            except (OSError, subprocess.TimeoutExpired):
                pass

    def close(self) -> None:
        if self.closed:
            return
        self.closed = True
        try:
            if self.used:
                ok = self.unload()
                self.log("model unloaded from VRAM" if ok else "model unload request failed")
        finally:
            self.stop_owned()
