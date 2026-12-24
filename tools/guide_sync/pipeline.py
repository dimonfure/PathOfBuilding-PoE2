"""Two-step check/sync pipeline with guards and incremental translation."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from adapters import parse_guide
from blocks import apply_translation, block_hash, extract_blocks, render_tree
from cache import TranslationCache
from detect import detect_site, is_cloudflare_stub, sha256_text
from dictionary import Dictionary
from paths import cache_path, guide_dir, l10n_exact, l10n_stats, translator_config
from render import write_guide_html
from source import SourceError, load_source
from store import backup_file, load_json, load_translator_config, save_json
from translate import Translator

Progress = Callable[[str, int], None]


class GuardError(RuntimeError):
    pass


def emit_progress(progress: Progress | None, message: str, percent: int) -> None:
    if progress:
        progress(message, percent)
    else:
        print(f"[{percent:3d}%] {message}", flush=True)


def load_previous_meta(root: Path, guide_id: str) -> dict[str, Any]:
    return load_json(guide_dir(root, guide_id) / "meta.json", {})


def resolve_source(guide: dict[str, Any], *, path: str | None, text: str | None) -> tuple[str, str, str]:
    source = guide.get("source") or ""
    if text is not None:
        return load_source(text=text, title=guide.get("id") or "Pasted guide")
    if path:
        return load_source(path=path)
    if source.startswith(("http://", "https://")):
        return load_source(url=source)
    if source:
        return load_source(path=source)
    raise SourceError(f"Guide {guide.get('id')} has no source")


def inspect_guide(root: Path, guide: dict[str, Any], *, path: str | None = None, text: str | None = None) -> dict[str, Any]:
    html, kind, origin = resolve_source(guide, path=path, text=text)
    if is_cloudflare_stub(html):
        raise GuardError("Cloudflare stub received; previous version kept")
    site = guide.get("site") or detect_site(origin)
    parsed = parse_guide(html, site, origin)
    previous = load_previous_meta(root, guide["id"])
    unchanged = bool(previous) and previous.get("updated") == parsed.get("updated") and previous.get("changelog_hash") == parsed.get("changelog_hash")
    return {
        "html": html,
        "kind": kind,
        "origin": origin,
        "parsed": parsed,
        "previous": previous,
        "unchanged": unchanged,
        "site": site,
    }


def check_guide(root: Path, guide: dict[str, Any], progress: Progress | None = None, **kwargs: Any) -> dict[str, Any]:
    emit_progress(progress, f"check {guide['id']}", 10)
    info = inspect_guide(root, guide, **kwargs)
    parsed = info["parsed"]
    emit_progress(progress, "metadata compared", 100)
    return {
        "ok": True,
        "id": guide["id"],
        "changed": not info["unchanged"],
        "updated": parsed.get("updated"),
        "changelog_hash": parsed.get("changelog_hash"),
        "what_changed": parsed.get("what_changed") or "",
        "title": parsed.get("title"),
    }


def _guard_content(previous: dict[str, Any], parsed: dict[str, Any], html: str) -> None:
    if is_cloudflare_stub(html):
        raise GuardError("Cloudflare stub received; previous version kept")
    old_len = int(previous.get("text_length") or 0)
    new_len = int(parsed.get("text_length") or 0)
    if old_len > 0 and new_len < old_len * 0.5:
        raise GuardError(
            f"New text is {new_len} chars, less than 50% of previous {old_len}; write cancelled"
        )


def _backup_previous(out_dir: Path) -> None:
    backup_file(out_dir / "guide.html")
    backup_file(out_dir / "guide_en.html")
    backup_file(out_dir / "meta.json")


def _write_english_html(out_dir: Path, guide: dict[str, Any], info: dict[str, Any], meta: dict[str, Any]) -> None:
    parsed = info["parsed"]
    write_guide_html(
        out_dir / "guide_en.html",
        title=meta.get("title") or parsed.get("title") or guide["id"],
        site=meta.get("site") or info["site"],
        updated=meta.get("updated") or parsed.get("updated"),
        what_changed=parsed.get("what_changed") or "",
        pob_url=meta.get("pob_url") or parsed.get("pob_url"),
        pob_code=meta.get("pob_code") or parsed.get("pob_code"),
        content_html=parsed["content_html"],
        lang="en",
    )


def _base_meta(guide: dict[str, Any], info: dict[str, Any], *, what_changed: str, block_count: int) -> dict[str, Any]:
    parsed = info["parsed"]
    return {
        "id": guide["id"],
        "title": parsed.get("title"),
        "site": info["site"],
        "source": guide.get("source"),
        "origin": info["origin"],
        "updated": parsed.get("updated"),
        "changelog": parsed.get("changelog") or [],
        "changelog_hash": parsed.get("changelog_hash"),
        "what_changed": what_changed,
        "pob_url": parsed.get("pob_url"),
        "pob_code": parsed.get("pob_code"),
        "planner_url": parsed.get("planner_url"),
        "content_hash": sha256_text(parsed["plain"]),
        "text_length": parsed.get("text_length"),
        "block_count": block_count,
    }


def sync_guide(
    root: Path,
    guide: dict[str, Any],
    *,
    path: str | None = None,
    text: str | None = None,
    force: bool = False,
    identity: bool = False,
    no_translate: bool = False,
    progress: Progress | None = None,
) -> dict[str, Any]:
    emit_progress(progress, f"sync {guide['id']}: fetch", 5)
    try:
        info = inspect_guide(root, guide, path=path, text=text)
    except GuardError:
        _backup_previous(guide_dir(root, guide["id"]))
        raise
    parsed = info["parsed"]
    previous = info["previous"]
    out_dir = guide_dir(root, guide["id"])
    english_html = out_dir / "guide_en.html"
    translated_html = out_dir / "guide.html"
    ready = english_html.is_file() and (no_translate or translated_html.is_file())
    if info["unchanged"] and not force and ready:
        emit_progress(progress, "unchanged, skip translation", 100)
        return {
            "ok": True,
            "id": guide["id"],
            "changed": False,
            "updated": parsed.get("updated"),
            "translated_blocks": 0,
            "cached_blocks": 0,
        }

    try:
        _guard_content(previous, parsed, info["html"])
    except GuardError:
        _backup_previous(out_dir)
        raise

    if no_translate:
        emit_progress(progress, "write english original", 90)
        meta = _base_meta(
            guide,
            info,
            what_changed=parsed.get("what_changed") or previous.get("what_changed") or "",
            block_count=int(previous.get("block_count") or 0),
        )
        if previous and info["unchanged"]:
            meta = previous
        out_dir.mkdir(parents=True, exist_ok=True)
        _write_english_html(out_dir, guide, info, meta)
        save_json(out_dir / "meta.json", meta)
        emit_progress(progress, "done", 100)
        return {
            "ok": True,
            "id": guide["id"],
            "changed": True,
            "updated": meta.get("updated"),
            "translated_blocks": 0,
            "cached_blocks": 0,
            "what_changed": meta.get("what_changed"),
            "pob_url": meta.get("pob_url"),
            "pob_code": meta.get("pob_code"),
        }

    if info["unchanged"] and not force and translated_html.is_file() and not english_html.is_file():
        emit_progress(progress, "write english original", 90)
        meta = previous or _base_meta(guide, info, what_changed=parsed.get("what_changed") or "", block_count=0)
        out_dir.mkdir(parents=True, exist_ok=True)
        _write_english_html(out_dir, guide, info, meta)
        save_json(out_dir / "meta.json", meta)
        emit_progress(progress, "done", 100)
        return {
            "ok": True,
            "id": guide["id"],
            "changed": False,
            "updated": meta.get("updated"),
            "translated_blocks": 0,
            "cached_blocks": 0,
        }

    emit_progress(progress, "split blocks", 20)
    tree, blocks = extract_blocks(parsed["content_html"])
    dictionary = Dictionary(l10n_exact(root), l10n_stats(root))
    cache = TranslationCache(cache_path(root))
    translator = Translator(load_translator_config(translator_config(root)), identity=identity)
    translated_blocks = 0
    cached_blocks = 0
    total = max(len(blocks), 1)
    what_changed_parts: list[str] = []

    for i, block in enumerate(blocks, start=1):
        digest = block_hash(block["source"], translator.model if not identity else "identity")
        cached = cache.get(digest)
        terms = dictionary.terms_in(block["plain"])
        if cached is None:
            emit_progress(progress, f"translate block {i}/{len(blocks)}", 20 + int(70 * i / total))
            cached = translator.translate_block(block["source"], terms)
            cache.put(digest, block["source"], cached, translator.model if not identity else "identity")
            translated_blocks += 1
            if previous:
                what_changed_parts.append(block["plain"][:160])
        else:
            cached_blocks += 1
        apply_translation(block, cached, terms)

    emit_progress(progress, "write output", 95)
    content_html = render_tree(tree)
    what_changed = parsed.get("what_changed") or ""
    if what_changed_parts and previous:
        what_changed = (what_changed + " | " if what_changed else "") + "Обновлены фрагменты: " + "; ".join(what_changed_parts[:5])
    meta = _base_meta(guide, info, what_changed=what_changed, block_count=len(blocks))
    out_dir.mkdir(parents=True, exist_ok=True)
    _write_english_html(out_dir, guide, info, meta)
    write_guide_html(
        out_dir / "guide.html",
        title=meta["title"] or guide["id"],
        site=meta["site"],
        updated=meta["updated"],
        what_changed=meta["what_changed"],
        pob_url=meta["pob_url"],
        pob_code=meta["pob_code"],
        content_html=content_html,
    )
    save_json(out_dir / "meta.json", meta)
    cache.save()
    emit_progress(progress, "done", 100)
    return {
        "ok": True,
        "id": guide["id"],
        "changed": True,
        "updated": meta["updated"],
        "translated_blocks": translated_blocks,
        "cached_blocks": cached_blocks,
        "what_changed": meta["what_changed"],
        "pob_url": meta["pob_url"],
        "pob_code": meta["pob_code"],
    }
