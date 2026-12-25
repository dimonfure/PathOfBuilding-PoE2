"""Sanitize scraped guide HTML, keep images local, and render Maxroll tabs."""

from __future__ import annotations

import hashlib
import re
from html import escape
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urljoin, urlparse
from urllib.request import Request, urlopen

from htmltree import VOID, Node, find_all, parse_html, serialize, text_content, walk

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

DROP_TEXT = {
    "get link",
    "follow",
    "unfollow",
    "share",
    "copy link",
    "x",
    "[x]",
    "×",
}
SOCIAL_HOSTS = (
    "twitter.com",
    "x.com",
    "facebook.com",
    "discord.gg",
    "discord.com",
    "reddit.com",
    "youtube.com/maxroll",
    "twitch.tv",
)
BAD_STYLE_RE = re.compile(
    r"(?:position\s*:\s*(?:absolute|fixed|sticky))|(?:transform\s*:)",
    re.I,
)
IMG_ATTRS = ("src", "data-src", "data-lazy-src", "data-original")


def lexical_html(node: Any) -> str:
    if node is None:
        return ""
    if isinstance(node, str):
        return f"<p>{escape(node)}</p>" if node.strip() else ""
    if isinstance(node, list):
        return "".join(lexical_html(item) for item in node)
    if not isinstance(node, dict):
        return ""
    if "root" in node and "type" not in node:
        return lexical_html(node["root"])
    kind = node.get("type")
    children = "".join(lexical_html(child) for child in node.get("children") or [])
    if kind == "text":
        text = escape(str(node.get("text") or ""))
        fmt = int(node.get("format") or 0)
        if fmt & 1:
            text = f"<strong>{text}</strong>"
        if fmt & 2:
            text = f"<em>{text}</em>"
        return text
    if kind == "linebreak":
        return "<br>"
    if kind == "embed":
        label = node.get("text") or node.get("id") or ""
        return escape(str(label))
    if kind == "link":
        href = escape(str(node.get("url") or node.get("href") or "#"), quote=True)
        return f'<a href="{href}">{children}</a>'
    if kind == "heading":
        tag = str(node.get("tag") or "h3")
        if tag not in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            tag = "h3"
        return f"<{tag}>{children}</{tag}>"
    if kind == "quote":
        return f"<blockquote>{children}</blockquote>"
    if kind == "list":
        tag = "ol" if node.get("listType") == "number" or node.get("tag") == "ol" else "ul"
        return f"<{tag}>{children}</{tag}>"
    if kind == "listitem":
        return f"<li>{children}</li>"
    if kind in {"paragraph", "root"}:
        if kind == "root":
            return children
        return f"<p>{children}</p>" if children.strip() else ""
    return children


def gem_label(gem_id: str) -> str:
    raw = (gem_id or "").split("/")[-1]
    raw = re.sub(r"^(?:SkillGem|SupportGem|MetaGem)", "", raw)
    raw = re.sub(r"(?<!^)([A-Z])", r" \1", raw)
    return raw.replace("  ", " ").strip() or gem_id


def gem_slug(gem_id: str) -> str:
    raw = (gem_id or "").split("/")[-1]
    raw = re.sub(r"^(?:SkillGem|SupportGem|MetaGem)", "", raw)
    return re.sub(r"[^a-z0-9]", "", raw.lower())


def icon_map_from_html(html: str) -> dict[str, str]:
    mapping: dict[str, str] = {}
    for url in re.findall(r"https://[^\"'\s>]+/skillicons/[^\"'\s>]+\.(?:webp|png|jpg)", html or "", re.I):
        stem = Path(urlparse(url).path).stem.lower()
        mapping[stem] = url
        mapping[re.sub(r"[^a-z0-9]", "", stem)] = url
    return mapping


def gem_icon_url(gem_id: str, icons: dict[str, str] | None = None) -> str:
    slug = gem_slug(gem_id)
    if not slug or not icons:
        return ""
    if slug in icons:
        return icons[slug]
    for stem, url in icons.items():
        if slug in stem or stem in slug:
            return url
    return ""


def gem_chip(gem_id: str, icons: dict[str, str] | None = None) -> str:
    label = escape(gem_label(gem_id))
    icon = gem_icon_url(gem_id, icons)
    img = f'<img src="{escape(icon, quote=True)}" alt="{label}">' if icon else ""
    return f'<span class="gem-chip">{img}{label}</span>'


def render_skill_rotations(rotations: list[Any], icons: dict[str, str] | None = None) -> str:
    if not rotations:
        return ""
    blocks = ['<section class="skill-rotations"><h3>Skill rotation</h3>']
    for rotation in rotations:
        if not isinstance(rotation, dict):
            continue
        name = escape(str(rotation.get("name") or "Rotation"))
        blocks.append(f'<div class="skill-rotation"><h4>{name}</h4><div class="skill-row">')
        for idx, group in enumerate(rotation.get("groups") or [], start=1):
            if not isinstance(group, dict):
                continue
            note = escape(str(group.get("text") or ""))
            gem_ids = []
            for gem in group.get("gems") or []:
                if isinstance(gem, dict) and gem.get("id"):
                    gem_ids.append(str(gem.get("id")))
                elif gem:
                    gem_ids.append(str(gem))
            gem_html = "".join(gem_chip(gem_id, icons) for gem_id in gem_ids) or "<span class=\"gem-chip\">Skill</span>"
            blocks.append(
                f'<div class="skill-step"><span class="step-n">{idx}</span>'
                f'<div class="step-body">{gem_html}'
                + (f'<div class="step-note">{note}</div>' if note else "")
                + "</div></div>"
            )
        blocks.append("</div></div>")
    blocks.append("</section>")
    return "".join(blocks)


def render_skill_steps(skills: dict[str, Any] | None, icons: dict[str, str] | None = None) -> str:
    if not isinstance(skills, dict):
        return ""
    steps = skills.get("steps") or []
    if not steps:
        return ""
    parts = ['<section class="skill-setup"><h3>Skills</h3>']
    for step in steps:
        if not isinstance(step, dict):
            continue
        parts.append(f"<h4>{escape(str(step.get('name') or 'Setup'))}</h4>")
        for group in step.get("skills") or []:
            gem_ids = []
            for gem in (group or {}).get("gems") or []:
                if isinstance(gem, dict) and gem.get("id"):
                    gem_ids.append(str(gem.get("id")))
            if gem_ids:
                parts.append('<div class="skill-row">' + "".join(gem_chip(gid, icons) for gid in gem_ids) + "</div>")
    parts.append("</section>")
    return "".join(parts)


def render_accordion(title: str, items: list[dict[str, str]], section_id: str) -> str:
    if not items:
        return ""
    parts = [f'<section id="{escape(section_id, quote=True)}"><h2>{escape(title)}</h2>']
    for item in items:
        summary = escape(item.get("title") or item.get("date") or title)
        body = item.get("html") or f"<p>{escape(item.get('text') or '')}</p>"
        parts.append(f"<details><summary>{summary}</summary><div class=\"acc-body\">{body}</div></details>")
    parts.append("</section>")
    return "".join(parts)


def render_variant_tabs(profiles: list[dict[str, Any]], icons: dict[str, str] | None = None) -> str:
    if not profiles:
        return ""
    buttons = []
    panels = []
    for idx, profile in enumerate(profiles):
        name = str(profile.get("name") or f"Variant {idx + 1}")
        tab_id = f"variant-{idx}"
        selected = "true" if idx == 0 else "false"
        hidden = "" if idx == 0 else " hidden"
        buttons.append(
            f'<button type="button" class="tab-btn{" active" if idx == 0 else ""}" '
            f'role="tab" aria-selected="{selected}" data-tab="{tab_id}">{escape(name)}</button>'
        )
        body = [f'<div class="tab-panel" id="{tab_id}" role="tabpanel"{hidden}>']
        body.append(f"<h3>{escape(name)}</h3>")
        notes = profile.get("widgetNotes") or {}
        for key in ("equipment", "skills", "passives", "ascendancy", "skillPriority"):
            html = lexical_html(notes.get(key))
            if html.strip():
                body.append(f'<div class="variant-notes">{html}</div>')
        body.append(render_skill_steps(profile.get("skills") if isinstance(profile.get("skills"), dict) else None, icons))
        body.append(render_skill_rotations(profile.get("skillRotations") or [], icons))
        body.append("</div>")
        panels.append("".join(body))
    return (
        '<section id="build-variants" class="guide-tabs">'
        "<h2>Build variants</h2>"
        f'<div class="tab-bar" role="tablist">{"".join(buttons)}</div>'
        f'{"".join(panels)}</section>'
    )


def article_images_html(article_html: str) -> str:
    if not article_html:
        return ""
    tree = parse_html(article_html)
    tags: list[str] = []
    seen: set[str] = set()
    for node in find_all(tree, "img"):
        src = node.attr("src") or node.attr("data-src") or _first_srcset(node.attr("srcset") or node.attr("data-srcset"))
        if not src or src in seen:
            continue
        if any(skip in src for skip in ("/images/game-icons/", "/images/team/", "youtube.com")):
            continue
        seen.add(src)
        node.set_attr("src", src)
        tags.append(serialize(node))
    if not tags:
        return ""
    return '<section class="guide-images skill-row">' + "".join(tags) + "</section>"


def maxroll_structured_html(post: dict[str, Any] | None, article_html: str = "") -> str | None:
    if not isinstance(post, dict):
        return None
    blocks = post.get("gutenbergBlock") or []
    profile = None
    for block in blocks:
        if isinstance(block, dict) and isinstance(block.get("plannerProfile"), dict):
            profile = block["plannerProfile"]
            break
    if not profile:
        return None
    data = profile.get("data") or {}
    if isinstance(data, str):
        return None
    parts = ['<article class="guide-article">']
    title = post.get("title")
    if title:
        parts.append(f"<h1>{escape(str(title))}</h1>")
    notes = data.get("globalNotes") or {}
    intro = lexical_html(notes.get("intro"))
    if intro:
        parts.append(f'<section id="introduction"><h2>Introduction</h2>{intro}</section>')
    images = article_images_html(article_html)
    if images:
        parts.append(images)
    icons = icon_map_from_html(article_html)
    profiles = [item for item in (data.get("profiles") or []) if isinstance(item, dict)]
    parts.append(render_variant_tabs(profiles, icons))
    summary = lexical_html(notes.get("summary"))
    if summary:
        parts.append(f'<section id="summary"><h2>Summary</h2>{summary}</section>')
    faqs = []
    for item in ((data.get("noteLists") or {}).get("faqs") or []):
        if not isinstance(item, dict):
            continue
        html = lexical_html(item.get("text"))
        text = re.sub(r"<[^>]+>", " ", html)
        faqs.append({"title": str(item.get("title") or text[:80] or "FAQ"), "html": html, "text": text})
    parts.append(render_accordion("FAQ", faqs, "faq"))
    changelog = []
    for item in ((data.get("noteLists") or {}).get("changelog") or []):
        if not isinstance(item, dict):
            continue
        html = lexical_html(item.get("text"))
        changelog.append(
            {
                "title": str(item.get("title") or ""),
                "html": html,
                "text": re.sub(r"<[^>]+>", " ", html),
            }
        )
    parts.append(render_accordion("Changelog", changelog, "changelog"))
    parts.append("</article>")
    html = "".join(parts)
    return html if len(re.sub(r"<[^>]+>", "", html)) > 80 else None


DANGEROUS_TAGS = {
    "script", "iframe", "object", "embed", "form", "input", "textarea",
    "select", "base",
}
URL_ATTRS = {
    "href", "src", "xlink:href", "action", "formaction", "poster", "cite", "data",
}
SAFE_DATA_IMAGE_RE = re.compile(
    r"^data:image/(?:png|jpe?g|gif|webp|avif|bmp)(?:;|,)",
    re.I,
)
BUILTIN_TAB_MARKERS = (
    'querySelectorAll(".tab-btn")',
    'addEventListener("click"',
)


def is_builtin_tab_script(node: Node) -> bool:
    if node.tag != "script":
        return False
    body = text_content(node)
    return all(marker in body for marker in BUILTIN_TAB_MARKERS)


def sanitize_html(html: str, *, keep_builtin_script: bool = False) -> str:
    skip = None
    if keep_builtin_script:
        skip = {
            "style", "noscript", "svg", "iframe", "object", "embed",
            "input", "textarea", "select", "base",
        }
    tree = parse_html(html, skip=skip)
    _sanitize_node(tree, keep_builtin_script=keep_builtin_script)
    return serialize(tree)


def _sanitize_node(node: Node, *, keep_builtin_script: bool = False) -> None:
    kept: list[Node] = []
    for child in node.children:
        if child.tag == "#text":
            kept.append(child)
            continue
        _sanitize_node(child, keep_builtin_script=keep_builtin_script)
        if child.tag == "form":
            kept.extend(child.children)
            continue
        if _should_drop(child, keep_builtin_script=keep_builtin_script):
            continue
        _clean_attrs(child)
        kept.append(child)
    node.children = kept


def _should_drop(node: Node, *, keep_builtin_script: bool = False) -> bool:
    if node.tag in DANGEROUS_TAGS:
        if keep_builtin_script and is_builtin_tab_script(node):
            return False
        return True
    if node.tag == "meta":
        equiv = (node.attr("http-equiv") or "").strip().lower()
        if equiv == "refresh":
            return True
    if node.tag == "link":
        rel = (node.attr("rel") or "").strip().lower()
        if "import" in rel.split():
            return True
    if node.tag in {"button", "nav"}:
        label = re.sub(r"\s+", " ", text_content(node)).strip().lower()
        if node.tag == "button":
            if not label or label in DROP_TEXT or len(label) <= 2:
                return True
            if label in DROP_TEXT:
                return True
        if node.tag == "nav" and "table of contents" not in label and len(label) < 40:
            return True
    if node.tag == "a":
        href = (node.attr("href") or "").lower()
        label = re.sub(r"\s+", " ", text_content(node)).strip().lower()
        if any(host in href for host in SOCIAL_HOSTS) and (not label or len(label) <= 2):
            return True
        classes = (node.attr("class") or "").lower()
        if "social" in classes and not label:
            return True
    classes = (node.attr("class") or "").lower()
    if any(token in classes for token in ("followbutton", "social", "sharebutton")):
        label = text_content(node).strip().lower()
        if label in DROP_TEXT or not label:
            return True
    return False


def _safe_url(value: str, *, attr: str) -> str | None:
    raw = (value or "").strip()
    if not raw:
        return ""
    compact = re.sub(r"[\s\x00-\x1f]+", "", raw).lower()
    if compact.startswith(("javascript:", "vbscript:", "livescript:")):
        return None
    if compact.startswith("data:"):
        if attr in {"src", "poster"} and SAFE_DATA_IMAGE_RE.match(compact):
            return raw
        return None
    return raw


def _clean_attrs(node: Node) -> None:
    cleaned: list[tuple[str, str | None]] = []
    for key, value in node.attrs:
        name = (key or "").lower()
        if name.startswith("on"):
            continue
        if name in URL_ATTRS and value is not None:
            safe = _safe_url(value, attr=name)
            if safe is None:
                continue
            cleaned.append((key, safe))
            continue
        cleaned.append((key, value))
    node.attrs = cleaned
    style = node.attr("style")
    if style and BAD_STYLE_RE.search(style):
        node.attrs = [(k, v) for k, v in node.attrs if k != "style"]
    if node.tag == "img":
        src = node.attr("src") or node.attr("data-src") or _first_srcset(node.attr("srcset") or node.attr("data-srcset"))
        if src:
            safe = _safe_url(src, attr="src")
            if safe:
                node.set_attr("src", safe)
            else:
                node.attrs = [(k, v) for k, v in node.attrs if k != "src"]


def _first_srcset(value: str) -> str:
    if not value:
        return ""
    first = value.split(",")[0].strip().split(" ")[0]
    return first


def collect_image_urls(html: str, base: str = "") -> list[str]:
    tree = parse_html(html)
    urls: list[str] = []
    seen: set[str] = set()
    for node in walk(tree):
        if node.tag != "img" and node.tag != "source":
            continue
        candidates = [node.attr(name) for name in IMG_ATTRS]
        candidates.append(_first_srcset(node.attr("srcset") or node.attr("data-srcset")))
        for raw in candidates:
            url = (raw or "").strip()
            if not url or url.startswith("data:"):
                continue
            if base:
                url = urljoin(base, url)
            if url not in seen:
                seen.add(url)
                urls.append(url)
    return urls


def download_images(
    html: str,
    assets_dir: Path,
    *,
    base: str = "",
    fetch: Callable[[str], bytes] | None = None,
) -> str:
    assets_dir.mkdir(parents=True, exist_ok=True)
    mapping: dict[str, str] = {}
    getter = fetch or _fetch_bytes
    for url in collect_image_urls(html, base=base):
        name = _asset_name(url)
        dest = assets_dir / name
        if not dest.is_file() or dest.stat().st_size == 0:
            try:
                dest.write_bytes(getter(url))
            except Exception:
                continue
        if dest.is_file() and dest.stat().st_size > 0:
            mapping[url] = f"assets/{name}"
    if not mapping:
        return html
    tree = parse_html(html)
    for node in walk(tree):
        if node.tag not in {"img", "source"}:
            continue
        src = node.attr("src") or node.attr("data-src") or _first_srcset(node.attr("srcset"))
        abs_src = urljoin(base, src) if base and src else src
        local = mapping.get(abs_src) or mapping.get(src)
        if local:
            node.set_attr("src", local)
            node.attrs = [(k, v) for k, v in node.attrs if k not in {"srcset", "data-src", "data-srcset"}]
    return serialize(tree)


def rewrite_local_images(html: str, assets_dir: Path) -> str:
    if not assets_dir.is_dir():
        return html
    tree = parse_html(html)
    for node in walk(tree):
        if node.tag != "img":
            continue
        src = node.attr("src")
        if src.startswith("assets/"):
            continue
        name = _asset_name(src) if src else ""
        if name and (assets_dir / name).is_file():
            node.set_attr("src", f"assets/{name}")
    return serialize(tree)


def _asset_name(url: str) -> str:
    parsed = urlparse(url)
    suffix = Path(parsed.path).suffix.lower()
    if suffix not in {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg", ".avif"}:
        suffix = ".img"
    digest = hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]
    stem = re.sub(r"[^a-zA-Z0-9_-]+", "", Path(parsed.path).stem)[:24] or "img"
    return f"{stem}-{digest}{suffix}"


def _fetch_bytes(url: str) -> bytes:
    req = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "image/*,*/*;q=0.8"})
    with urlopen(req, timeout=20) as resp:
        return resp.read()


def extract_toc(html: str) -> tuple[str, list[tuple[str, str]]]:
    tree = parse_html(html)
    items: list[tuple[str, str]] = []
    used: set[str] = set()
    for node in walk(tree):
        if node.tag not in {"h2", "h3"}:
            continue
        title = text_content(node).strip()
        if not title:
            continue
        slug = node.attr("id") or re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-") or f"h{len(items)+1}"
        base = slug
        n = 2
        while slug in used:
            slug = f"{base}-{n}"
            n += 1
        used.add(slug)
        node.set_attr("id", slug)
        items.append((slug, title))
    return serialize(tree), items
