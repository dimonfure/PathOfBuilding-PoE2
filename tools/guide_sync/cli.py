"""CLI for PoB: check/sync/add/remove/pause/export/import."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

from browse import browse_file
from detect import detect_site
from extension import build_extension
from launcher import open_live_guide, run_cdp_watch
from pack import PackError, export_guide, import_guide
from self_update import apply_update
from paths import (
    browser_extension_dir,
    browser_profile_dir,
    guide_dir,
    guides_config,
    live_dir,
    migrate_legacy_data,
    repo_root,
    set_data_dir,
    translator_config,
)
from pipeline import GuardError, check_guide, make_session, persist_pasted_source, sync_guide
from source import SourceError, is_text_path, title_from_text
from store import SITES, STATUSES, find_guide, load_guides, load_translator_config, save_guides

SYNC_RESULT_FIELDS = (
    "updated",
    "what_changed",
    "pob_code",
    "pob_url",
    "planner_url",
    "etag",
    "last_modified",
    "content_hash",
    "last_sync",
    "source",
)


def _force_utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")


def _print_result(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False), flush=True)


def _error(message: str, **extra: object) -> int:
    payload = {"ok": False, "error": message}
    payload.update(extra)
    _print_result(payload)
    return 1


def _load(root: Path) -> tuple[Path, list]:
    path = guides_config(root)
    return path, load_guides(path)


def _select(guides: list, guide_id: str | None, include_paused: bool = False) -> list:
    if guide_id:
        item = find_guide(guides, guide_id)
        if not item:
            raise SourceError(f"Unknown guide id: {guide_id}")
        return [item]
    selected = []
    for item in guides:
        if item.get("status") == "paused" and not include_paused:
            continue
        selected.append(item)
    return selected


def _require_id_for_override(args: argparse.Namespace) -> None:
    if (getattr(args, "file", None) or getattr(args, "text", None)) and not args.id:
        command = getattr(args, "command", "sync")
        raise SourceError(f"{command} --file and --text require --id")


def merge_sync_results(path: Path, results: list[dict]) -> None:
    latest = load_guides(path)
    by_id = {item.get("id"): item for item in latest if item.get("id")}
    for result in results:
        if result.get("ok") is False:
            continue
        item = by_id.get(result.get("id"))
        if not item:
            continue
        for field in SYNC_RESULT_FIELDS:
            if field in result and result[field] is not None:
                item[field] = result[field]
    save_guides(path, latest)


def _maybe_store_text_source(root: Path, guide: dict, file_path: str | None) -> None:
    if not file_path:
        return
    path = Path(file_path)
    if not path.is_file():
        return
    if not (is_text_path(path) or path.name.lower() in {".paste.txt", "paste.txt"}):
        return
    text = path.read_text(encoding="utf-8")
    persist_pasted_source(root, guide, text)
    if not guide.get("title"):
        guide["title"] = title_from_text(text, guide.get("id") or "Pasted guide")


def cmd_add(args: argparse.Namespace) -> int:
    root = repo_root(args.root)
    path, guides = _load(root)
    if find_guide(guides, args.id):
        raise SourceError(f"Guide already exists: {args.id}")
    source = args.url or args.file
    if not source:
        raise SourceError("add requires --url or --file")
    site = args.site or detect_site(source)
    if site not in SITES:
        raise SourceError(f"Unknown site: {site}")
    guide = {
        "id": args.id,
        "site": site,
        "source": source,
        "status": args.status,
        "updated": None,
    }
    if args.file:
        _maybe_store_text_source(root, guide, args.file)
    if args.title:
        guide["title"] = args.title
    guides.append(guide)
    save_guides(path, guides)
    _print_result({"ok": True, "added": args.id, "source": guide.get("source")})
    return 0


def _safe_guide_id(guide_id: str) -> str:
    cleaned = "".join(ch if ch.isalnum() or ch in "-_" else "-" for ch in str(guide_id or "guide"))
    return cleaned or "guide"


def cmd_rebuild_extension(args: argparse.Namespace) -> int:
    root = repo_root(args.root)
    _, guides = _load(root)
    built = build_extension(root, browser_extension_dir(root), guides)
    _print_result({"ok": True, "rebuilt": True, "entries": built.get("entries", 0)})
    return 0


def cmd_remove(args: argparse.Namespace) -> int:
    root = repo_root(args.root)
    path, guides = _load(root)
    kept = [item for item in guides if item.get("id") != args.id]
    if len(kept) == len(guides):
        raise SourceError(f"Unknown guide id: {args.id}")
    save_guides(path, kept)
    directory = guide_dir(root, args.id)
    if directory.is_dir():
        shutil.rmtree(directory)
    user_root = live_dir(root)
    export_json = user_root / f"{args.id}.json"
    if export_json.is_file():
        export_json.unlink()
    paste = user_root / f".paste-{_safe_guide_id(args.id)}.paste.txt"
    if paste.is_file():
        paste.unlink()
    ext_dir = browser_extension_dir(root)
    if ext_dir.is_dir() or kept:
        build_extension(root, ext_dir, kept)
    leftovers = []
    if directory.exists():
        leftovers.append(str(directory))
    if export_json.exists():
        leftovers.append(str(export_json))
    if leftovers:
        raise SourceError("Guide files were not fully deleted: " + ", ".join(leftovers))
    _print_result({"ok": True, "removed": args.id, "cache_kept": True})
    return 0


def cmd_pause(args: argparse.Namespace) -> int:
    root = repo_root(args.root)
    path, guides = _load(root)
    item = find_guide(guides, args.id)
    if not item:
        raise SourceError(f"Unknown guide id: {args.id}")
    item["status"] = "active" if args.resume else "paused"
    save_guides(path, guides)
    _print_result({"ok": True, "id": args.id, "status": item["status"]})
    return 0


def _run_each(args: argparse.Namespace, fn, cleanup=None) -> int:
    results = []
    errors = 0
    try:
        _require_id_for_override(args)
        root = repo_root(args.root)
        _, guides = _load(root)
        selected = _select(guides, args.id)
        for item in selected:
            try:
                result = fn(root, item, args)
                if "id" not in result:
                    result["id"] = item.get("id")
                results.append(result)
            except (GuardError, SourceError, RuntimeError, FileNotFoundError, PackError, TimeoutError, OSError, ValueError) as exc:
                errors += 1
                results.append({"ok": False, "id": item.get("id"), "error": str(exc)})
                print(f"[err] {item.get('id')}: {exc}", flush=True)
    finally:
        if cleanup is not None:
            cleanup()
    merge_sync_results(guides_config(root), results)
    _print_result({"ok": errors == 0, "results": results})
    return 1 if errors else 0


def cmd_check(args: argparse.Namespace) -> int:
    def run(root, item, ns):
        return check_guide(root, item, path=ns.file, text=ns.text)

    return _run_each(args, run)


def cmd_sync(args: argparse.Namespace) -> int:
    no_translate = bool(getattr(args, "no_translate", False))
    session = None
    if not args.identity and not no_translate:
        session = make_session(load_translator_config(translator_config(repo_root(args.root))))

    def run(root, item, ns):
        return sync_guide(
            root,
            item,
            path=ns.file,
            text=ns.text,
            force=ns.force,
            identity=ns.identity,
            no_translate=no_translate,
            session=session,
        )

    def cleanup() -> None:
        # One model load for all guides, then free the VRAM before the game starts.
        if session is not None:
            if session.used:
                print("[ 99%] unload model", flush=True)
            session.close()

    return _run_each(args, run, cleanup)


def cmd_cdp_watch(args: argparse.Namespace) -> int:
    """Hold the live-guide CDP session until the browser profile exits. No stdout JSON."""
    return run_cdp_watch(Path(args.profile_dir), Path(args.ext_dir), int(args.port))


def cmd_open(args: argparse.Namespace) -> int:
    """Open a web guide live with the pre-translated overlay. Never starts or calls Ollama."""
    root = repo_root(args.root)
    _, guides = _load(root)
    item = find_guide(guides, args.id)
    if not item:
        raise SourceError(f"Unknown guide id: {args.id}")
    url = str(item.get("source") or "")
    if not url.startswith(("http://", "https://")):
        raise SourceError("open handles web guides only; local guides use guide.html")
    mode = "en" if getattr(args, "no_translate", False) else "ru"
    ext_dir = browser_extension_dir(root)
    built = build_extension(root, ext_dir, guides, open_id=args.id, mode=mode)
    launched = open_live_guide(url, ext_dir, browser_profile_dir(root))
    payload = {
        "ok": True,
        "opened": args.id,
        "url": url,
        "mode": mode,
        "translations": built["entries"],
        "has_translation": (guide_dir(root, args.id) / "translations.json").is_file(),
    }
    payload.update(launched)
    _print_result(payload)
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    root = repo_root(args.root)
    dest = Path(args.out)
    export_guide(root, args.id, dest)
    _print_result({"ok": True, "exported": str(dest)})
    return 0


def cmd_browse(_args: argparse.Namespace) -> int:
    chosen = browse_file()
    print(chosen, flush=True)
    return 0


def cmd_self_update(args: argparse.Namespace) -> int:
    root = None
    try:
        root = repo_root(args.root)
    except FileNotFoundError:
        root = Path(args.root).resolve() if args.root else None
    payload = apply_update(root=root, check_only=args.check)
    _print_result(payload)
    return 0 if payload.get("ok") else 1


def cmd_import(args: argparse.Namespace) -> int:
    root = repo_root(args.root)
    import_guide(root, args.id, Path(args.src))
    _print_result({"ok": True, "imported": args.id})
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="guide_sync", description="Sync and translate PoE 2 guides")
    parser.add_argument("--root", help="Repository root")
    parser.add_argument("--data-dir", help="Writable directory for guides, config, cache and progress")
    parser.add_argument("--no-translate", action="store_true", help="Update guide_en.html and meta.json only")
    sub = parser.add_subparsers(dest="command", required=True)

    add = sub.add_parser("add")
    add.add_argument("--id", required=True)
    add.add_argument("--site", choices=SITES)
    add.add_argument("--url")
    add.add_argument("--file")
    add.add_argument("--title")
    add.add_argument("--status", choices=STATUSES, default="active")
    add.set_defaults(func=cmd_add)

    remove = sub.add_parser("remove")
    remove.add_argument("--id", required=True)
    remove.set_defaults(func=cmd_remove)

    rebuild = sub.add_parser("rebuild-extension")
    rebuild.set_defaults(func=cmd_rebuild_extension)

    pause = sub.add_parser("pause")
    pause.add_argument("--id", required=True)
    pause.add_argument("--resume", action="store_true")
    pause.set_defaults(func=cmd_pause)

    for name, func in (("check", cmd_check), ("sync", cmd_sync)):
        cmd = sub.add_parser(name)
        cmd.add_argument("--id")
        cmd.add_argument("--file")
        cmd.add_argument("--text")
        if name == "sync":
            cmd.add_argument("--force", action="store_true")
            cmd.add_argument("--identity", action="store_true", help="Skip the translator (tests/offline)")
            cmd.add_argument(
                "--no-translate",
                action="store_true",
                default=argparse.SUPPRESS,
                help="Update guide_en.html and meta.json only",
            )
        cmd.set_defaults(func=func)

    export = sub.add_parser("export")
    export.add_argument("--id", required=True)
    export.add_argument("--out", required=True)
    export.set_defaults(func=cmd_export)

    imp = sub.add_parser("import")
    imp.add_argument("--id", required=True)
    imp.add_argument("--src", required=True)
    imp.set_defaults(func=cmd_import)

    open_cmd = sub.add_parser("open", help="Open a web guide live with the RU overlay (no Ollama)")
    open_cmd.add_argument("--id", required=True)
    open_cmd.set_defaults(func=cmd_open)

    watch_cmd = sub.add_parser("cdp-watch", help=argparse.SUPPRESS)
    watch_cmd.add_argument("--profile-dir", required=True)
    watch_cmd.add_argument("--ext-dir", required=True)
    watch_cmd.add_argument("--port", required=True, type=int)
    watch_cmd.set_defaults(func=cmd_cdp_watch)

    browse = sub.add_parser("browse")
    browse.set_defaults(func=cmd_browse)

    self_update = sub.add_parser("self-update", help="Download guide_sync.exe from the fork GitHub Releases")
    self_update.add_argument("--check", action="store_true", help="Compare hashes without replacing the executable")
    self_update.set_defaults(func=cmd_self_update)
    return parser


def _argv_from_args_file(argv: list[str]) -> list[str]:
    if "--args-file" not in argv:
        return argv
    index = argv.index("--args-file")
    if index + 1 >= len(argv):
        raise SourceError("--args-file requires a path")
    path = Path(argv[index + 1])
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, list) or not all(isinstance(item, str) for item in payload):
        raise SourceError("--args-file must contain a JSON array of strings")
    return payload


def main(argv: list[str] | None = None) -> int:
    _force_utf8()
    parser = build_parser()
    try:
        raw = list(sys.argv[1:] if argv is None else argv)
        args = parser.parse_args(_argv_from_args_file(raw))
        if args.data_dir:
            set_data_dir(args.data_dir)
            if args.command != "browse":
                migrate_legacy_data(repo_root(args.root))
        return args.func(args)
    except SystemExit as exc:
        if exc.code in (0, None):
            return 0
        if isinstance(exc.code, str):
            return _error(exc.code)
        return int(exc.code) if isinstance(exc.code, int) else 1
    except (GuardError, SourceError, RuntimeError, FileNotFoundError, PackError, TimeoutError, OSError, ValueError) as exc:
        return _error(str(exc))
    except Exception as exc:  # noqa: BLE001 - CLI must not print a traceback
        return _error(str(exc))


if __name__ == "__main__":
    sys.exit(main())
