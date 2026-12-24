"""Two-step check/sync pipeline with guards and incremental translation."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from adapters import parse_guide
from blocks import apply_translation, block_hash, extract_blocks, llm_text, render_tree
from cache import TranslationCache
from detect import detect_site, is_cloudflare_stub, sha256_text
from dictionary import Dictionary
from htmlguide import download_images, rewrite_local_images, sanitize_html
from paths import PACKAGE_DIR, cache_path, guide_dir, l10n_exact, l10n_stats, translator_config
from pobcode import convert_planner, convert_planner_url, is_planner_url
from render import write_guide_html
from source import SourceError, absolutize_urls, fetch_url_meta, load_source
from store import backup_file, load_json, load_translator_config, save_json
from translate import Translator, group_batches

Progress = Callable[[str, int], None]


class GuardError(RuntimeError):
    pass


def emit_progress(progress: Progress | None, message: str, percent: int) -> None:
    line = f"[{percent:3d}%] {message}"
    if progress:
        progress(message, percent)
    print(line, flush=True)
    try:
        (PACKAGE_DIR / ".progress.txt").write_text(line, encoding="utf-8")
    except OSError:
        pass


def load_previous_meta(root: Path, guide_id: str) -> dict[str, Any]:
    return load_json(guide_dir(root, guide_id) / "meta.json", {})


def resolve_source(
    guide: dict[str, Any],
    *,
    path: str | None,
    text: str | None,
    previous: dict[str, Any] | None = None,
) -> tuple[str, str, str, dict[str, Any]]:
    source = guide.get("source") or ""
    if text is not None:
        html, kind, origin = load_source(text=text, title=guide.get("id") or "Pasted guide")
        return html, kind, origin, {}
    if path:
        html, kind, origin = load_source(path=path)
        return html, kind, origin, {}
    if source.startswith(("http://", "https://")):
        prev = previous or {}
        html, meta = fetch_url_meta(
            source,
            etag=prev.get("http_etag"),
            last_modified=prev.get("http_last_modified"),
        )
        if html is None:
            return "", "url", source, {"not_modified": True, **meta}
        return absolutize_urls(html, source), "url", source, meta
    if source:
        html, kind, origin = load_source(path=source)
        return html, kind, origin, {}
    raise SourceError(f"Guide {guide.get('id')} has no source")


def inspect_guide(root: Path, guide: dict[str, Any], *, path: str | None = None, text: str | None = None) -> dict[str, Any]:
    previous = load_previous_meta(root, guide["id"])
    html, kind, origin, http_meta = resolve_source(guide, path=path, text=text, previous=previous)
    if http_meta.get("not_modified"):
        return {
            "html": html,
            "kind": kind,
            "origin": origin,
            "parsed": {},
            "previous": previous,
            "unchanged": True,
            "site": guide.get("site") or detect_site(origin),
            "http_meta": http_meta,
            "not_modified": True,
        }
    if is_cloudflare_stub(html):
        raise GuardError("Cloudflare stub received; previous version kept")
    site = guide.get("site") or detect_site(origin)
    parsed = parse_guide(html, site, origin)
    _attach_pob_code(root, parsed)
    content_hash = sha256_text(html)
    unchanged = bool(previous) and previous.get("updated") == parsed.get("updated") and previous.get("changelog_hash") == parsed.get("changelog_hash")
    if previous.get("source_hash") and previous.get("source_hash") == content_hash:
        unchanged = True
    return {
        "html": html,
        "kind": kind,
        "origin": origin,
        "parsed": parsed,
        "previous": previous,
        "unchanged": unchanged,
        "site": site,
        "http_meta": http_meta,
        "source_hash": content_hash,
        "not_modified": False,
    }


def check_guide(root: Path, guide: dict[str, Any], progress: Progress | None = None, **kwargs: Any) -> dict[str, Any]:
    emit_progress(progress, f"check {guide['id']}", 10)
    info = inspect_guide(root, guide, **kwargs)
    if info.get("not_modified"):
        emit_progress(progress, "unchanged (ETag)", 100)
        previous = info["previous"]
        return {
            "ok": True,
            "id": guide["id"],
            "changed": False,
            "updated": previous.get("updated"),
            "changelog_hash": previous.get("changelog_hash"),
            "what_changed": previous.get("what_changed") or "",
            "title": previous.get("title"),
        }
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


def _tree_json(root: Path) -> Path:
    latest = root / "src" / "TreeData" / "1_0" / "tree.json"
    if latest.is_file():
        return latest
    return root / "src" / "TreeData" / "0_5" / "tree.json"


def _attach_pob_code(root: Path, parsed: dict[str, Any]) -> None:
    if is_planner_url(parsed.get("pob_url")):
        parsed["planner_url"] = parsed.get("planner_url") or parsed.get("pob_url")
        parsed["pob_url"] = None
    planner_url = parsed.get("planner_url")
    if parsed.get("pob_code") or not planner_url:
        return
    tree_json = _tree_json(root)
    code = None
    cached = parsed.get("_planner")
    if isinstance(cached, dict):
        code = convert_planner(cached, tree_json=tree_json)
    if not code:
        code = convert_planner_url(str(planner_url), cached=cached if isinstance(cached, dict) else None, tree_json=tree_json)
    parsed["pob_code"] = code
    parsed.pop("_planner", None)


def _localize_images(out_dir: Path, html: str, origin: str) -> str:
    assets = out_dir / "assets"
    base = origin if origin.startswith(("http://", "https://")) else ""
    try:
        html = download_images(html, assets, base=base)
    except Exception:
        pass
    return rewrite_local_images(html, assets)


def _write_english_html(out_dir: Path, guide: dict[str, Any], info: dict[str, Any], meta: dict[str, Any]) -> None:
    parsed = info["parsed"]
    content = parsed.get("content_html") or ""
    content = _localize_images(out_dir, content, info.get("origin") or "")
    parsed["content_html"] = content
    write_guide_html(
        out_dir / "guide_en.html",
        title=meta.get("title") or parsed.get("title") or guide["id"],
        site=meta.get("site") or info["site"],
        updated=meta.get("updated") or parsed.get("updated"),
        what_changed=parsed.get("what_changed") or "",
        pob_url=meta.get("pob_url") or parsed.get("pob_url"),
        pob_code=meta.get("pob_code") or parsed.get("pob_code"),
        content_html=content,
        lang="en",
    )


def _base_meta(guide: dict[str, Any], info: dict[str, Any], *, what_changed: str, block_count: int) -> dict[str, Any]:
    parsed = info["parsed"]
    http_meta = info.get("http_meta") or {}
    pob_url = parsed.get("pob_url")
    if is_planner_url(pob_url):
        pob_url = None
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
        "pob_url": pob_url,
        "pob_code": parsed.get("pob_code"),
        "planner_url": parsed.get("planner_url"),
        "content_hash": sha256_text(parsed.get("plain") or ""),
        "source_hash": info.get("source_hash"),
        "http_etag": http_meta.get("etag"),
        "http_last_modified": http_meta.get("last_modified"),
        "text_length": parsed.get("text_length"),
        "block_count": block_count,
    }


def _translate_blocks(
    blocks: list[dict[str, Any]],
    dictionary: Dictionary,
    cache: TranslationCache,
    translator: Translator,
    previous: dict[str, Any],
    progress: Progress | None,
) -> tuple[int, int, list[str]]:
    translated_blocks = 0
    cached_blocks = 0
    what_changed_parts: list[str] = []
    total = max(len(blocks), 1)
    pending: list[dict[str, Any]] = []

    def flush_pending() -> None:
        nonlocal translated_blocks
        if not pending:
            return
        groups = group_batches([{"text": item["plain"]} for item in pending])
        for group in groups:
            payload = [(pending[i]["plain"], pending[i]["terms"]) for i in group]
            first = pending[group[0]]["index"] + 1
            emit_progress(
                progress,
                f"translate block {first}/{len(blocks)}",
                20 + int(70 * first / total),
            )
            results = translator.translate_batch(payload)
            if len(results) != len(group):
                results = [translator.translate_block(text, terms) for text, terms in payload]
            for local_i, result in zip(group, results):
                item = pending[local_i]
                cache.put(item["digest"], item["plain"], result, translator.model if not translator.identity else "identity")
                apply_translation(item["block"], result, item["terms"])
                translated_blocks += 1
                if previous:
                    what_changed_parts.append(item["plain"][:160])
                emit_progress(
                    progress,
                    f"translate block {item['index'] + 1}/{len(blocks)}",
                    20 + int(70 * (item["index"] + 1) / total),
                )
        pending.clear()

    for i, block in enumerate(blocks, start=1):
        plain = llm_text(block)
        digest = block_hash(block["source"], translator.model if not translator.identity else "identity")
        cached = cache.get(digest)
        terms = dictionary.terms_in(plain)
        if translator.identity:
            apply_translation(block, block["source"], terms)
            cached_blocks += 0
            if cached is None:
                cache.put(digest, block["source"], block["source"], "identity")
                translated_blocks += 1
            else:
                cached_blocks += 1
            continue
        if cached is None:
            pending.append(
                {
                    "index": i - 1,
                    "block": block,
                    "plain": plain,
                    "terms": terms,
                    "digest": digest,
                }
            )
        else:
            flush_pending()
            cached_blocks += 1
            apply_translation(block, cached, terms)
            emit_progress(progress, f"translate block {i}/{len(blocks)}", 20 + int(70 * i / total))
    flush_pending()
    return translated_blocks, cached_blocks, what_changed_parts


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
    previous = info["previous"]
    out_dir = guide_dir(root, guide["id"])
    english_html = out_dir / "guide_en.html"
    translated_html = out_dir / "guide.html"
    ready = english_html.is_file() and (no_translate or translated_html.is_file())
    if (info.get("not_modified") or info["unchanged"]) and not force and ready:
        emit_progress(progress, "unchanged, skip translation", 100)
        parsed = info.get("parsed") or previous
        return {
            "ok": True,
            "id": guide["id"],
            "changed": False,
            "updated": parsed.get("updated") or previous.get("updated"),
            "translated_blocks": 0,
            "cached_blocks": 0,
        }

    parsed = info["parsed"]
    try:
        _guard_content(previous, parsed, info["html"])
    except GuardError:
        _backup_previous(out_dir)
        raise

    parsed["content_html"] = sanitize_html(parsed.get("content_html") or "")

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
    out_dir.mkdir(parents=True, exist_ok=True)
    parsed["content_html"] = _localize_images(out_dir, parsed["content_html"], info.get("origin") or "")
    tree, blocks = extract_blocks(parsed["content_html"])
    dictionary = Dictionary(l10n_exact(root), l10n_stats(root))
    cache = TranslationCache(cache_path(root))
    translator = Translator(load_translator_config(translator_config(root)), identity=identity)
    translated_blocks, cached_blocks, what_changed_parts = _translate_blocks(
        blocks, dictionary, cache, translator, previous, progress
    )

    emit_progress(progress, "write output", 95)
    content_html = render_tree(tree)
    what_changed = parsed.get("what_changed") or ""
    if what_changed_parts and previous:
        what_changed = (what_changed + " | " if what_changed else "") + "Обновлены фрагменты: " + "; ".join(what_changed_parts[:5])
    meta = _base_meta(guide, info, what_changed=what_changed, block_count=len(blocks))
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
