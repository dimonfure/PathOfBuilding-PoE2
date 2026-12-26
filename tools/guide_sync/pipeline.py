"""Two-step check/sync pipeline with guards and incremental translation."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from adapters import parse_guide
from blocks import apply_translation, block_hash, extract_blocks, llm_text, render_tree
from cache import TranslationCache
from detect import detect_site, is_cloudflare_stub, sha256_text
from dictionary import Dictionary
from glossary import Glossary
from htmlguide import download_images, rewrite_local_images, sanitize_html
from instructions import load_instructions
from ollama import OllamaSession
from overlay import extract_segments, load_translations, save_translations, translate_segments, translations_path
from paths import cache_path, guide_dir, l10n_exact, l10n_stats, progress_path, translator_config
from pobcode import convert_planner, convert_planner_url, is_planner_url
from render import write_guide_html
from source import (
    SourceError,
    absolutize_urls,
    fetch_url_meta,
    is_text_path,
    load_source,
    title_from_text,
)
from store import backup_file, load_json, load_translator_config, save_json
from translate import Translator, group_batches

Progress = Callable[[str, int], None]


class GuardError(RuntimeError):
    pass


def _sync_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _result_meta(guide: dict[str, Any], meta: dict[str, Any] | None, previous: dict[str, Any] | None = None) -> dict[str, Any]:
    meta = meta or {}
    previous = previous or {}
    payload = {
        "updated": meta.get("updated") if meta.get("updated") is not None else previous.get("updated"),
        "what_changed": meta.get("what_changed") if meta.get("what_changed") is not None else previous.get("what_changed") or "",
        "pob_url": meta.get("pob_url") if "pob_url" in meta else previous.get("pob_url"),
        "pob_code": meta.get("pob_code") if "pob_code" in meta else previous.get("pob_code"),
        "planner_url": meta.get("planner_url") if "planner_url" in meta else previous.get("planner_url"),
        "etag": meta.get("http_etag") or meta.get("etag") or previous.get("http_etag") or previous.get("etag"),
        "last_modified": meta.get("http_last_modified") or meta.get("last_modified") or previous.get("http_last_modified") or previous.get("last_modified"),
        "content_hash": meta.get("content_hash") or meta.get("source_hash") or previous.get("content_hash") or previous.get("source_hash"),
        "last_sync": _sync_stamp(),
        "translation_stale": bool(meta.get("translation_stale") if "translation_stale" in meta else previous.get("translation_stale")),
        "translated_source_hash": meta.get("translated_source_hash") or previous.get("translated_source_hash"),
    }
    source = guide.get("source")
    if source:
        payload["source"] = source
    return payload


def emit_progress(progress: Progress | None, message: str, percent: int) -> None:
    line = f"[{percent:3d}%] {message}"
    if progress:
        progress(message, percent)
    print(line, flush=True)
    try:
        progress_path().write_text(line, encoding="utf-8")
    except OSError:
        pass


def load_previous_meta(root: Path, guide_id: str) -> dict[str, Any]:
    return load_json(guide_dir(root, guide_id) / "meta.json", {})


def _has_translation(out_dir: Path) -> bool:
    return translations_path(out_dir).is_file() or (out_dir / "guide.html").is_file()


def _translation_is_fresh(previous: dict[str, Any] | None, source_hash: str | None, out_dir: Path) -> bool:
    previous = previous or {}
    if previous.get("translation_stale"):
        return False
    if not _has_translation(out_dir):
        return False
    translated_hash = previous.get("translated_source_hash") or previous.get("source_hash")
    return bool(source_hash) and translated_hash == source_hash


def _apply_translation_state(
    meta: dict[str, Any],
    previous: dict[str, Any],
    out_dir: Path,
    source_hash: str | None,
    *,
    translated: bool,
) -> dict[str, Any]:
    if translated:
        meta["translated_source_hash"] = source_hash
        meta["translation_stale"] = False
        return meta
    if previous.get("translated_source_hash"):
        meta["translated_source_hash"] = previous.get("translated_source_hash")
    elif previous.get("source_hash") and _has_translation(out_dir):
        meta["translated_source_hash"] = previous.get("source_hash")
    stale = False
    if _has_translation(out_dir):
        translated_hash = meta.get("translated_source_hash") or previous.get("translated_source_hash") or previous.get("source_hash")
        stale = bool(previous.get("translation_stale")) or (bool(source_hash) and translated_hash != source_hash)
    meta["translation_stale"] = stale
    return meta


SHARED_PASTE_NAMES = {".paste.txt", "paste.txt"}


def _guide_title(guide: dict[str, Any], text: str | None = None) -> str:
    named = str(guide.get("title") or "").strip()
    if named:
        return named
    if text:
        return title_from_text(text, str(guide.get("id") or "Pasted guide"))
    return str(guide.get("id") or "Pasted guide")


def persist_pasted_source(root: Path, guide: dict[str, Any], text: str) -> Path:
    out_dir = guide_dir(root, guide["id"])
    out_dir.mkdir(parents=True, exist_ok=True)
    dest = out_dir / "source.txt"
    dest.write_text(text, encoding="utf-8")
    guide["source"] = str(dest)
    return dest


def _read_text_file(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _resolve_local_path(root: Path, guide: dict[str, Any], path: str) -> str:
    file_path = Path(path)
    own = guide_dir(root, guide["id"]) / "source.txt"
    if file_path.name.lower() in SHARED_PASTE_NAMES and own.is_file():
        return str(own)
    return path


def resolve_source(
    guide: dict[str, Any],
    *,
    path: str | None,
    text: str | None,
    previous: dict[str, Any] | None = None,
    root: Path | None = None,
) -> tuple[str, str, str, dict[str, Any]]:
    source = guide.get("source") or ""
    if text is not None:
        if root is not None:
            persist_pasted_source(root, guide, text)
        html, kind, origin = load_source(text=text, title=_guide_title(guide, text))
        return html, kind, origin, {}
    if path:
        resolved = _resolve_local_path(root, guide, path) if root is not None else path
        file_path = Path(resolved)
        if file_path.is_file() and (is_text_path(file_path) or file_path.name.lower() in SHARED_PASTE_NAMES):
            pasted = _read_text_file(file_path)
            if root is not None:
                persist_pasted_source(root, guide, pasted)
            html, kind, origin = load_source(text=pasted, title=_guide_title(guide, pasted))
            return html, kind, origin, {}
        html, kind, origin = load_source(path=resolved, title=_guide_title(guide))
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
        resolved = _resolve_local_path(root, guide, source) if root is not None else source
        file_path = Path(resolved)
        if file_path.is_file() and is_text_path(file_path):
            pasted = _read_text_file(file_path)
            html, kind, origin = load_source(text=pasted, title=_guide_title(guide, pasted))
            return html, kind, origin, {}
        html, kind, origin = load_source(path=resolved, title=_guide_title(guide))
        return html, kind, origin, {}
    raise SourceError(f"Guide {guide.get('id')} has no source")


def is_live_guide(guide: dict[str, Any], *, path: str | None = None, text: str | None = None) -> bool:
    """Web guides open as the live site with a pre-translated overlay instead of offline HTML."""
    return path is None and text is None and str(guide.get("source") or "").startswith(("http://", "https://"))


def make_session(config: dict[str, Any]) -> OllamaSession:
    return OllamaSession(
        str(config.get("base_url") or ""),
        str(config.get("model") or ""),
        provider=config.get("provider"),
        timeout=float(config.get("timeout") or 10),
        autostart=bool(config.get("autostart_ollama", True)),
        log=lambda message: print(f"[ollama] {message}", flush=True),
    )


def _close_session(session: OllamaSession, progress: Progress | None) -> None:
    if session.used:
        emit_progress(progress, "unload model", 96)
    session.close()


def inspect_guide(
    root: Path,
    guide: dict[str, Any],
    *,
    path: str | None = None,
    text: str | None = None,
    use_cache_headers: bool = True,
) -> dict[str, Any]:
    previous = load_previous_meta(root, guide["id"])
    validators = previous if use_cache_headers else {}
    html, kind, origin, http_meta = resolve_source(guide, path=path, text=text, previous=validators, root=root)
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
    _guard_content(previous, parsed, html)
    _attach_pob_code(root, parsed)
    content_hash = sha256_text(html)
    prev_hash = previous.get("source_hash") if previous else None
    unchanged = bool(prev_hash) and prev_hash == content_hash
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
    if new_len <= 0:
        raise GuardError("New text is 0 chars; write cancelled")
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
    *,
    ignore_cache: bool = False,
) -> tuple[int, int, list[str]]:
    translated_blocks = 0
    cached_blocks = 0
    what_changed_parts: list[str] = []
    total = max(len(blocks), 1)
    pending: list[dict[str, Any]] = []
    skip_cache = ignore_cache or bool(getattr(translator, "ignore_cache", False))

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
                cache.save()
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
        cached = None if skip_cache else cache.get(digest)
        terms = dictionary.terms_in(plain)
        if translator.identity:
            apply_translation(block, block["source"], terms)
            cached_blocks += 0
            if cached is None:
                cache.put(digest, block["source"], block["source"], "identity")
                cache.save()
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


def _sync_live(
    root: Path,
    guide: dict[str, Any],
    info: dict[str, Any],
    *,
    no_translate: bool,
    identity: bool,
    session: OllamaSession | None,
    progress: Progress | None,
    force: bool = False,
) -> dict[str, Any]:
    previous = info["previous"]
    parsed = info["parsed"]
    out_dir = guide_dir(root, guide["id"])
    out_dir.mkdir(parents=True, exist_ok=True)
    if no_translate:
        emit_progress(progress, "write output", 90)
        meta = _base_meta(
            guide,
            info,
            what_changed=parsed.get("what_changed") or previous.get("what_changed") or "",
            block_count=int(previous.get("block_count") or 0),
        )
        _apply_translation_state(meta, previous, out_dir, info.get("source_hash") or previous.get("source_hash"), translated=False)
        save_json(out_dir / "meta.json", meta)
        emit_progress(progress, "done", 100)
        result = {"ok": True, "id": guide["id"], "changed": True, "translated_blocks": 0, "cached_blocks": 0, "skipped_translation": True}
        result.update(_result_meta(guide, meta, previous))
        return result

    emit_progress(progress, "collect segments", 15)
    instructions = load_instructions(root)
    dictionary = Dictionary(l10n_exact(root), l10n_stats(root), instructions.terms)
    segments = extract_segments(info["html"], Glossary.from_dictionary(dictionary))
    config = load_translator_config(translator_config(root))
    own_session = None
    if session is None and not identity:
        session = own_session = make_session(config)
    translator = Translator(
        config,
        identity=identity,
        system_prompt=instructions.system,
        session=session,
        ignore_cache=force,
    )
    cache = TranslationCache(cache_path(root))
    old_keys = set((load_translations(out_dir).get("entries") or {}).keys())
    def report(message: str, percent: int) -> None:
        emit_progress(progress, message, percent)

    try:
        entries, translated, cached = translate_segments(
            segments, dictionary, cache, translator, report, ignore_cache=force
        )
    except Exception:
        cache.save()
        raise
    finally:
        if own_session is not None:
            _close_session(own_session, progress)

    emit_progress(progress, "write output", 95)
    what_changed = parsed.get("what_changed") or ""
    if old_keys:
        fresh = [entry["en"][:160] for key, entry in entries.items() if key not in old_keys]
        if fresh:
            what_changed = (what_changed + " | " if what_changed else "") + "Обновлены фрагменты: " + "; ".join(fresh[:5])
    meta = _base_meta(guide, info, what_changed=what_changed, block_count=len(segments))
    _apply_translation_state(meta, previous, out_dir, info.get("source_hash") or previous.get("source_hash"), translated=True)
    save_translations(
        out_dir,
        guide_id=guide["id"],
        url=str(guide.get("source") or info["origin"]),
        model="identity" if translator.identity else translator.model,
        generated=_sync_stamp(),
        entries=entries,
    )
    save_json(out_dir / "meta.json", meta)
    cache.save()
    emit_progress(progress, "done", 100)
    result = {
        "ok": True,
        "id": guide["id"],
        "changed": True,
        "translated_blocks": translated,
        "cached_blocks": cached,
    }
    result.update(_result_meta(guide, meta, previous))
    return result


def sync_guide(
    root: Path,
    guide: dict[str, Any],
    *,
    path: str | None = None,
    text: str | None = None,
    force: bool = False,
    identity: bool = False,
    no_translate: bool = False,
    session: OllamaSession | None = None,
    progress: Progress | None = None,
) -> dict[str, Any]:
    emit_progress(progress, f"sync {guide['id']}: fetch", 5)
    out_dir = guide_dir(root, guide["id"])
    english_html = out_dir / "guide_en.html"
    translated_html = out_dir / "guide.html"
    live = is_live_guide(guide, path=path, text=text)
    if live:
        ready = (out_dir / "meta.json").is_file() and (no_translate or translations_path(out_dir).is_file())
    else:
        ready = english_html.is_file() and (no_translate or translated_html.is_file())
    try:
        info = inspect_guide(root, guide, path=path, text=text, use_cache_headers=ready and not force)
    except GuardError:
        _backup_previous(out_dir)
        raise
    previous = info["previous"]
    source_hash = info.get("source_hash") or previous.get("source_hash")
    translation_fresh = _translation_is_fresh(previous, source_hash, out_dir)
    if (info.get("not_modified") or info["unchanged"]) and not force and ready and (no_translate or translation_fresh):
        emit_progress(progress, "unchanged, skip translation", 100)
        parsed = info.get("parsed") or previous
        result = {
            "ok": True,
            "id": guide["id"],
            "changed": False,
            "translated_blocks": 0,
            "cached_blocks": 0,
            "skipped_translation": not no_translate,
            "translation_stale": bool(previous.get("translation_stale")),
        }
        result.update(_result_meta(guide, parsed if isinstance(parsed, dict) else previous, previous))
        return result

    if info.get("not_modified") or not info.get("html") or not info.get("parsed"):
        try:
            info = inspect_guide(root, guide, path=path, text=text, use_cache_headers=False)
        except GuardError:
            _backup_previous(out_dir)
            raise
        previous = info["previous"]
        if info.get("not_modified") or not info.get("html") or not info.get("parsed"):
            _backup_previous(out_dir)
            raise GuardError("Guide page returned no content after HTTP 304; write cancelled")

    parsed = info["parsed"]
    try:
        _guard_content(previous, parsed, info["html"])
    except GuardError:
        _backup_previous(out_dir)
        raise

    parsed["content_html"] = sanitize_html(parsed.get("content_html") or "")

    if live:
        return _sync_live(
            root,
            guide,
            info,
            no_translate=no_translate,
            identity=identity,
            session=session,
            progress=progress,
            force=force,
        )

    if no_translate:
        emit_progress(progress, "write english original", 90)
        meta = _base_meta(
            guide,
            info,
            what_changed=parsed.get("what_changed") or previous.get("what_changed") or "",
            block_count=int(previous.get("block_count") or 0),
        )
        if previous and info["unchanged"]:
            meta = dict(previous)
        _apply_translation_state(meta, previous, out_dir, info.get("source_hash") or previous.get("source_hash"), translated=False)
        out_dir.mkdir(parents=True, exist_ok=True)
        _write_english_html(out_dir, guide, info, meta)
        save_json(out_dir / "meta.json", meta)
        emit_progress(progress, "done", 100)
        result = {
            "ok": True,
            "id": guide["id"],
            "changed": True,
            "translated_blocks": 0,
            "cached_blocks": 0,
            "skipped_translation": True,
        }
        result.update(_result_meta(guide, meta, previous))
        return result

    if info["unchanged"] and not force and translated_html.is_file() and not english_html.is_file():
        emit_progress(progress, "write english original", 90)
        meta = previous or _base_meta(guide, info, what_changed=parsed.get("what_changed") or "", block_count=0)
        out_dir.mkdir(parents=True, exist_ok=True)
        _write_english_html(out_dir, guide, info, meta)
        save_json(out_dir / "meta.json", meta)
        emit_progress(progress, "done", 100)
        result = {
            "ok": True,
            "id": guide["id"],
            "changed": False,
            "translated_blocks": 0,
            "cached_blocks": 0,
        }
        result.update(_result_meta(guide, meta, previous))
        return result

    emit_progress(progress, "split blocks", 20)
    out_dir.mkdir(parents=True, exist_ok=True)
    parsed["content_html"] = _localize_images(out_dir, parsed["content_html"], info.get("origin") or "")
    tree, blocks = extract_blocks(parsed["content_html"])
    instructions = load_instructions(root)
    dictionary = Dictionary(l10n_exact(root), l10n_stats(root), instructions.terms)
    cache = TranslationCache(cache_path(root))
    config = load_translator_config(translator_config(root))
    own_session = None
    if session is None and not identity:
        session = own_session = make_session(config)
    translator = Translator(
        config,
        identity=identity,
        system_prompt=instructions.system,
        session=session,
        ignore_cache=force,
    )
    try:
        translated_blocks, cached_blocks, what_changed_parts = _translate_blocks(
            blocks, dictionary, cache, translator, previous, progress, ignore_cache=force
        )
    except Exception:
        cache.save()
        raise
    finally:
        if own_session is not None:
            _close_session(own_session, progress)

    emit_progress(progress, "write output", 95)
    content_html = render_tree(tree)
    what_changed = parsed.get("what_changed") or ""
    if what_changed_parts and previous:
        what_changed = (what_changed + " | " if what_changed else "") + "Обновлены фрагменты: " + "; ".join(what_changed_parts[:5])
    meta = _base_meta(guide, info, what_changed=what_changed, block_count=len(blocks))
    _apply_translation_state(meta, previous, out_dir, info.get("source_hash") or previous.get("source_hash"), translated=True)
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
    result = {
        "ok": True,
        "id": guide["id"],
        "changed": True,
        "translated_blocks": translated_blocks,
        "cached_blocks": cached_blocks,
    }
    result.update(_result_meta(guide, meta, previous))
    return result
