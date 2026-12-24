"""Detect Cloudflare stubs, sites, PoB links and update metadata."""

from __future__ import annotations

import hashlib
import json
import re
from html import unescape
from typing import Any

CLOUDFLARE_MARKERS = (
    "just a moment...",
    "cf-browser-verification",
    "attention required! | cloudflare",
    "checking your browser before accessing",
    "enable javascript and cookies to continue",
    "cf-challenge",
    "cdn-cgi/challenge-platform",
)

POB_URL_RE = re.compile(
    r"https?://(?:www\.)?(?:pobb\.in|pastebin\.com|poe\.ninja|maxroll\.gg|mobalytics\.gg)"
    r"[^\s\"'<>]+",
    re.I,
)
POB_CODE_RE = re.compile(r"\b(eN[A-Za-z0-9+/_-]{60,}={0,2})\b")
DATE_META_RE = re.compile(
    r'(?:article:modified_time|og:updated_time|dateModified)["\s:=]+["\']?([0-9]{4}-[0-9]{2}-[0-9]{2}[^"\'<\s]*)',
    re.I,
)


def is_cloudflare_stub(html: str) -> bool:
    sample = html[:8000].lower()
    if len(html) < 20000 and any(marker in sample for marker in CLOUDFLARE_MARKERS):
        return True
    title = re.search(r"<title>(.*?)</title>", html, re.I | re.S)
    if title and "just a moment" in title.group(1).lower():
        return True
    return False


def detect_site(source: str) -> str:
    lower = source.lower()
    if "maxroll.gg" in lower:
        return "maxroll"
    if "mobalytics.gg" in lower:
        return "mobalytics"
    if "icy-veins.com" in lower:
        return "icy-veins"
    if "poe-vault.com" in lower or "poevault" in lower:
        return "poe-vault"
    if "pathofexile.com/forum" in lower or "poe-forum" in lower:
        return "poe-forum"
    return "other"


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def extract_json_ld(html: str) -> list[Any]:
    blobs: list[Any] = []
    for match in re.finditer(
        r'<script[^>]*type=["\']application/ld\+json["\'][^>]*>(.*?)</script>',
        html,
        re.I | re.S,
    ):
        raw = unescape(match.group(1)).strip()
        try:
            blobs.append(json.loads(raw))
        except json.JSONDecodeError:
            continue
    return blobs


def json_ld_field(html: str, field: str) -> str | None:
    def walk(obj: Any) -> str | None:
        if isinstance(obj, dict):
            if field in obj and isinstance(obj[field], str):
                return obj[field]
            for value in obj.values():
                found = walk(value)
                if found:
                    return found
        elif isinstance(obj, list):
            for item in obj:
                found = walk(item)
                if found:
                    return found
        return None

    for blob in extract_json_ld(html):
        found = walk(blob)
        if found:
            return found
    return None


def extract_updated(html: str) -> str | None:
    for field in ("dateModified", "datePublished"):
        value = json_ld_field(html, field)
        if value:
            return value[:10] if len(value) >= 10 else value
    match = DATE_META_RE.search(html)
    if match:
        return match.group(1)[:10]
    match = re.search(r'<time[^>]*datetime=["\']([^"\']+)["\']', html, re.I)
    if match:
        return match.group(1)[:10]
    return None


def extract_title(html: str) -> str:
    og = re.search(r'property=["\']og:title["\'][^>]*content=["\']([^"\']+)', html, re.I)
    if og:
        return unescape(og.group(1)).strip()
    heading = re.search(r"<h1\b[^>]*>(.*?)</h1>", html, re.I | re.S)
    if heading:
        return unescape(re.sub(r"<[^>]+>", "", heading.group(1))).strip()
    title = re.search(r"<title>(.*?)</title>", html, re.I | re.S)
    if title:
        return unescape(re.sub(r"<[^>]+>", "", title.group(1))).strip()
    return ""


def extract_pob(html: str) -> dict[str, str | None]:
    url = None
    for match in POB_URL_RE.finditer(html):
        candidate = match.group(0).rstrip(").,;]")
        lower = candidate.lower()
        if "maxroll.gg/poe2/planner/" in lower:
            continue
        if any(token in lower for token in ("pobb.in", "pastebin.com", "/pob", "path-of-building")):
            url = candidate
            break
    code = None
    code_match = POB_CODE_RE.search(html)
    if code_match:
        code = code_match.group(1)
    return {"pob_url": url, "pob_code": code}


def remix_context(html: str) -> dict[str, Any] | None:
    marker = "window.__remixContext"
    idx = html.find(marker)
    if idx < 0:
        return None
    eq = html.find("=", idx)
    if eq < 0:
        return None
    decoder = json.JSONDecoder()
    try:
        obj, _ = decoder.raw_decode(html[eq + 1 :].lstrip())
    except json.JSONDecodeError:
        return None
    return obj if isinstance(obj, dict) else None


def next_data(html: str) -> dict[str, Any] | None:
    match = re.search(
        r'<script[^>]*id=["\']__NEXT_DATA__["\'][^>]*>(.*?)</script>',
        html,
        re.I | re.S,
    )
    if not match:
        return None
    try:
        obj = json.loads(match.group(1))
    except json.JSONDecodeError:
        return None
    return obj if isinstance(obj, dict) else None


def changelog_hash(entries: list[dict[str, str]]) -> str:
    payload = json.dumps(entries, ensure_ascii=False, sort_keys=True)
    return sha256_text(payload)
