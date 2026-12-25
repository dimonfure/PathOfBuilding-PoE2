"""CLI for PoB: check/sync/add/remove/pause/export/import."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from browse import browse_file
from detect import detect_site
from pack import export_guide, import_guide
from paths import guides_config, migrate_legacy_data, repo_root, set_data_dir
from pipeline import GuardError, check_guide, sync_guide
from source import SourceError
from store import SITES, STATUSES, find_guide, load_guides, save_guides


def _print_result(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False), flush=True)


def _load(root: Path) -> tuple[Path, list]:
    path = guides_config(root)
    return path, load_guides(path)


def _select(guides: list, guide_id: str | None, include_paused: bool = False) -> list:
    if guide_id:
        item = find_guide(guides, guide_id)
        if not item:
            raise SystemExit(f"Unknown guide id: {guide_id}")
        return [item]
    selected = []
    for item in guides:
        if item.get("status") == "paused" and not include_paused:
            continue
        selected.append(item)
    return selected


def cmd_add(args: argparse.Namespace) -> int:
    root = repo_root(args.root)
    path, guides = _load(root)
    if find_guide(guides, args.id):
        raise SystemExit(f"Guide already exists: {args.id}")
    source = args.url or args.file
    if not source:
        raise SystemExit("add requires --url or --file")
    site = args.site or detect_site(source)
    if site not in SITES:
        raise SystemExit(f"Unknown site: {site}")
    guides.append(
        {
            "id": args.id,
            "site": site,
            "source": source,
            "status": args.status,
            "updated": None,
        }
    )
    save_guides(path, guides)
    _print_result({"ok": True, "added": args.id})
    return 0


def cmd_remove(args: argparse.Namespace) -> int:
    root = repo_root(args.root)
    path, guides = _load(root)
    kept = [item for item in guides if item.get("id") != args.id]
    if len(kept) == len(guides):
        raise SystemExit(f"Unknown guide id: {args.id}")
    save_guides(path, kept)
    _print_result({"ok": True, "removed": args.id})
    return 0


def cmd_pause(args: argparse.Namespace) -> int:
    root = repo_root(args.root)
    path, guides = _load(root)
    item = find_guide(guides, args.id)
    if not item:
        raise SystemExit(f"Unknown guide id: {args.id}")
    item["status"] = "active" if args.resume else "paused"
    save_guides(path, guides)
    _print_result({"ok": True, "id": args.id, "status": item["status"]})
    return 0


def _run_each(args: argparse.Namespace, fn) -> int:
    root = repo_root(args.root)
    _, guides = _load(root)
    selected = _select(guides, args.id)
    results = []
    errors = 0
    for item in selected:
        try:
            result = fn(root, item, args)
            results.append(result)
            if result.get("updated"):
                item["updated"] = result["updated"]
        except (GuardError, SourceError, RuntimeError, FileNotFoundError) as exc:
            errors += 1
            results.append({"ok": False, "id": item.get("id"), "error": str(exc)})
            print(f"[err] {item.get('id')}: {exc}", flush=True)
    if args.id is None:
        save_guides(guides_config(root), guides)
    elif selected:
        save_guides(guides_config(root), guides)
    _print_result({"ok": errors == 0, "results": results})
    return 1 if errors else 0


def cmd_check(args: argparse.Namespace) -> int:
    def run(root, item, ns):
        return check_guide(root, item, path=ns.file, text=ns.text)

    return _run_each(args, run)


def cmd_sync(args: argparse.Namespace) -> int:
    def run(root, item, ns):
        return sync_guide(
            root,
            item,
            path=ns.file,
            text=ns.text,
            force=ns.force,
            identity=ns.identity,
            no_translate=bool(getattr(ns, "no_translate", False)),
        )

    return _run_each(args, run)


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
    add.add_argument("--status", choices=STATUSES, default="active")
    add.set_defaults(func=cmd_add)

    remove = sub.add_parser("remove")
    remove.add_argument("--id", required=True)
    remove.set_defaults(func=cmd_remove)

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

    browse = sub.add_parser("browse")
    browse.set_defaults(func=cmd_browse)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.data_dir:
        set_data_dir(args.data_dir)
        if args.command != "browse":
            migrate_legacy_data(repo_root(args.root))
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
