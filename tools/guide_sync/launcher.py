"""Find a Chromium-based browser and open a live guide with the overlay extension."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import webbrowser
from dataclasses import dataclass
from pathlib import Path

BROWSER_ENV = "GUIDE_SYNC_BROWSER"


@dataclass(frozen=True)
class Browser:
    path: str
    kind: str  # "edge", "chromium" or "chrome"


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


def browser_command(browser: Browser, url: str, ext_dir: Path, profile_dir: Path) -> list[str]:
    args = [
        browser.path,
        f"--user-data-dir={profile_dir}",
        f"--load-extension={ext_dir}",
        f"--disable-extensions-except={ext_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        # Branded Chrome 137+ ignores --load-extension unless this feature is disabled.
        "--disable-features=DisableLoadExtensionCommandLineSwitch",
    ]
    if browser.kind in ("chrome", "chromium"):
        args.append("--enable-unsafe-extension-debugging")
    args.append(f"--app={url}")
    return args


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


def open_live_guide(url: str, ext_dir: Path, profile_dir: Path) -> dict:
    browser = find_browser()
    if browser is None:
        webbrowser.open(url)
        return {
            "overlay": False,
            "browser": None,
            "warning": "Microsoft Edge, Chromium or Google Chrome not found; opened without translation",
        }
    profile_dir.mkdir(parents=True, exist_ok=True)
    spawn_detached(browser_command(browser, url, ext_dir, profile_dir))
    return {"overlay": True, "browser": browser.path, "browser_kind": browser.kind}
