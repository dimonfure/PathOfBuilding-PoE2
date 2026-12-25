"""Load guide HTML from a URL, local file, MHTML archive or pasted text."""

from __future__ import annotations

import base64
import quopri
import re
from email import policy
from email.parser import BytesParser
from pathlib import Path
from urllib.parse import unquote, urljoin, urlparse
from urllib.request import Request, urlopen

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


class SourceError(RuntimeError):
    pass


def fetch_url(url: str, timeout: int = 30) -> str:
    html, _meta = fetch_url_meta(url, timeout=timeout)
    if html is None:
        raise SourceError(f"Failed to download {url}: empty response")
    return html


def fetch_url_meta(
    url: str,
    timeout: int = 30,
    *,
    etag: str | None = None,
    last_modified: str | None = None,
) -> tuple[str | None, dict[str, str | int | None]]:
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
    }
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified
    req = Request(url, headers=headers)
    try:
        with urlopen(req, timeout=timeout) as resp:
            status = getattr(resp, "status", 200) or 200
            meta = {
                "status": status,
                "etag": resp.headers.get("ETag"),
                "last_modified": resp.headers.get("Last-Modified"),
            }
            if status == 304:
                return None, meta
            raw = resp.read()
            charset = resp.headers.get_content_charset() or "utf-8"
    except Exception as exc:  # noqa: BLE001 - surface fetch errors to CLI
        code = getattr(exc, "code", None)
        if code == 304:
            hdrs = getattr(exc, "headers", {}) or {}
            return None, {
                "status": 304,
                "etag": hdrs.get("ETag") if hasattr(hdrs, "get") else etag,
                "last_modified": hdrs.get("Last-Modified") if hasattr(hdrs, "get") else last_modified,
            }
        raise SourceError(f"Failed to download {url}: {exc}") from exc
    return raw.decode(charset, errors="replace"), meta


def read_html_file(path: Path) -> str:
    raw = path.read_bytes()
    for encoding in ("utf-8", "utf-8-sig", "cp1251", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _decode_part(payload: bytes, encoding: str | None) -> bytes:
    enc = (encoding or "").lower()
    if enc == "quoted-printable":
        return quopri.decodestring(payload)
    if enc == "base64":
        return base64.b64decode(payload)
    return payload


def read_mhtml(path: Path) -> str:
    raw = path.read_bytes()
    message = BytesParser(policy=policy.default).parsebytes(raw)
    html = None
    resources: dict[str, tuple[str, bytes]] = {}
    parts = message.walk() if message.is_multipart() else [message]
    for part in parts:
        ctype = part.get_content_type()
        payload = part.get_payload(decode=True)
        if payload is None:
            raw_payload = part.get_payload()
            if isinstance(raw_payload, str):
                payload = _decode_part(raw_payload.encode("utf-8", "replace"), part.get("Content-Transfer-Encoding"))
            else:
                continue
        location = part.get("Content-Location") or part.get("Content-ID") or ""
        location = location.strip().strip("<>")
        if ctype == "text/html" and html is None:
            charset = part.get_content_charset() or "utf-8"
            html = payload.decode(charset, errors="replace")
        elif location:
            resources[location] = (ctype, payload)
            cid = part.get("Content-ID")
            if cid:
                resources[f"cid:{cid.strip('<>')}"] = (ctype, payload)
    if html is None:
        raise SourceError(f"No HTML part in {path}")
    return _inline_mhtml_resources(html, resources)


def _inline_mhtml_resources(html: str, resources: dict[str, tuple[str, bytes]]) -> str:
    if not resources:
        return html

    def replace(match: re.Match[str]) -> str:
        attr, quote, url = match.group(1), match.group(2), match.group(3)
        key = url
        if key not in resources:
            key = unquote(url)
        if key not in resources and url.startswith("cid:"):
            key = url
        hit = resources.get(key)
        if not hit:
            return match.group(0)
        ctype, payload = hit
        data = base64.b64encode(payload).decode("ascii")
        return f"{attr}={quote}data:{ctype};base64,{data}{quote}"

    return re.sub(
        r'\b(src|href)=(["\'])([^"\']+)\2',
        replace,
        html,
        flags=re.I,
    )


def title_from_text(text: str, fallback: str = "Pasted guide") -> str:
    for line in (text or "").splitlines():
        stripped = line.strip()
        if stripped:
            return stripped[:120]
    return fallback


def looks_like_html(text: str) -> bool:
    sample = (text or "").lstrip()[:400].lower()
    return sample.startswith("<!") or sample.startswith("<html") or "<body" in sample or "<article" in sample or "<p" in sample


def is_text_path(path: Path) -> bool:
    name = path.name.lower()
    if name in {".paste.txt", "paste.txt"} or name.endswith(".paste.txt"):
        return True
    return path.suffix.lower() in {".txt", ".text"}


def text_to_html(text: str, title: str = "Pasted guide") -> str:
    blocks = [chunk.strip() for chunk in re.split(r"\n\s*\n", (text or "").strip()) if chunk.strip()]
    body = "\n".join(f"<p>{_escape_text(block).replace(chr(10), '<br>')}</p>" for block in blocks)
    heading = title or title_from_text(text)
    return (
        "<!DOCTYPE html><html lang=\"en\"><head><meta charset=\"utf-8\">"
        f"<title>{_escape_text(heading)}</title></head><body><article>"
        f"<h1>{_escape_text(heading)}</h1>{body}</article></body></html>"
    )


def _escape_text(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def absolutize_urls(html: str, base: str | None) -> str:
    if not base:
        return html

    def repl(match: re.Match[str]) -> str:
        attr, quote, url = match.group(1), match.group(2), match.group(3)
        if url.startswith(("data:", "mailto:", "javascript:", "#")):
            return match.group(0)
        return f"{attr}={quote}{urljoin(base, url)}{quote}"

    return re.sub(r'\b(src|href)=(["\'])([^"\']+)\2', repl, html, flags=re.I)


def load_source(
    *,
    url: str | None = None,
    path: str | None = None,
    text: str | None = None,
    title: str = "Pasted guide",
) -> tuple[str, str, str]:
    """Return (html, kind, origin). kind is url|file|text."""
    if text is not None:
        heading = title if title and title != "Pasted guide" else title_from_text(text, title)
        return text_to_html(text, title=heading), "text", "pasted-text"
    if path:
        file_path = Path(path)
        if not file_path.is_file():
            raise SourceError(f"File not found: {path}")
        suffix = file_path.suffix.lower()
        if suffix in {".mhtml", ".mht"}:
            html = read_mhtml(file_path)
            return html, "file", str(file_path.resolve())
        raw = read_html_file(file_path)
        if is_text_path(file_path) or not looks_like_html(raw):
            heading = title if title and title != "Pasted guide" else title_from_text(raw, title)
            return text_to_html(raw, title=heading), "text", str(file_path.resolve())
        return raw, "file", str(file_path.resolve())
    if url:
        parsed = urlparse(url)
        if parsed.scheme in {"http", "https"}:
            html = fetch_url(url)
            return absolutize_urls(html, url), "url", url
        file_path = Path(url)
        if file_path.is_file():
            return load_source(path=str(file_path))
        raise SourceError(f"Unsupported source: {url}")
    raise SourceError("No source provided")
