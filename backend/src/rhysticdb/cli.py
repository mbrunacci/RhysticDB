"""Command line tools.  Usage (from backend/):

uv run rhysticdb bulk list                      # what Scryfall offers, and what we have
uv run rhysticdb bulk download oracle_cards     # download if Scryfall has a newer file
uv run rhysticdb bulk download oracle_cards --force
uv run rhysticdb bulk status                    # offline: what we have locally and how old
uv run rhysticdb bulk clean oracle_cards        # delete one type (asks first)
uv run rhysticdb bulk clean --all --yes         # delete everything without asking
uv run rhysticdb cards import                   # load oracle_cards into the local database
uv run rhysticdb cards import --only printings  # just one part: cards, tags or printings
uv run rhysticdb cards status
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import datetime, timezone

import httpx

from rhysticdb import db
from rhysticdb.cards import printings as printings_repo
from rhysticdb.cards import repo as cards_repo
from rhysticdb.cards import tags as tags_repo
from rhysticdb.config import settings
from rhysticdb.scryfall import ScryfallClient, ScryfallError
from rhysticdb.scryfall.bulk import BulkDataManager, remote_size


def _mb(n: int | None) -> str:
    if n is None:
        return "?"
    if n < 1_000_000:
        return f"{max(n / 1000, 0.1) if n else 0:,.1f} KB"
    return f"{n / 1_000_000:,.1f} MB" if n < 10_000_000 else f"{n / 1_000_000:,.0f} MB"


def _parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _age(value: str | None, now: datetime | None = None) -> str:
    """'3 days', '5 hours', 'just now' (from an ISO timestamp)."""
    then = _parse_time(value)
    if then is None:
        return "?"
    seconds = ((now or datetime.now(timezone.utc)) - then).total_seconds()
    for unit, size in (("day", 86400), ("hour", 3600), ("minute", 60)):
        if seconds >= size:
            n = int(seconds // size)
            return f"{n} {unit}{'s' if n != 1 else ''}"
    return "just now"


def bulk_status(mgr: BulkDataManager | None = None) -> None:
    mgr = mgr or BulkDataManager()
    statuses = mgr.local_status()
    if not statuses:
        print(f"No bulk data in {mgr.dir}")
        print("Get some with: uv run rhysticdb bulk download oracle_cards")
        return

    print(f"Local bulk data in {mgr.dir}\n")
    print(f"{'type':16} {'Scryfall data from':20} {'age':>9} {'records':>9} {'on disk':>9}  notes")
    total = 0
    for st in statuses:
        meta = st.meta or {}
        updated = _parse_time(meta.get("updated_at"))
        updated_str = updated.strftime("%Y-%m-%d %H:%M") if updated else "?"
        records = f"{meta['records']:,}" if meta.get("records") is not None else "?"
        notes = "; ".join(st.problems) or "ok"
        total += st.bytes_on_disk
        print(
            f"{st.bulk_type:16} {updated_str:20} {_age(meta.get('updated_at')):>9} "
            f"{records:>9} {_mb(st.bytes_on_disk):>9}  {notes}"
        )
    print(f"\nTotal on disk: {_mb(total)}")
    print("Offline view. Run 'uv run rhysticdb bulk list' to compare with Scryfall.")


def bulk_clean(
    bulk_type: str | None,
    yes: bool,
    mgr: BulkDataManager | None = None,
    confirm=input,
) -> int:
    mgr = mgr or BulkDataManager()
    files = mgr.files_for(bulk_type)
    what = bulk_type or "all bulk types"
    if not files:
        print(f"Nothing to delete for {what} in {mgr.dir}")
        return 0

    size = sum(f.stat().st_size for f in files)
    print(f"This will permanently delete {len(files)} file(s), {_mb(size)}, for {what}:")
    for f in files:
        print(f"  {f.name}")
    if not yes:
        try:
            answer = confirm("Delete them? [y/N] ")
        except EOFError:  # no input available (e.g. run from a script): treat as "no"
            answer = ""
        if answer.strip().lower() not in ("y", "yes"):
            print("Cancelled, nothing deleted. (Use --yes to skip this question.)")
            return 1

    deleted = mgr.clean(bulk_type)
    print(f"Deleted {len(deleted)} file(s). Download again any time with 'bulk download'.")
    return 0


async def _bulk_list() -> None:
    async with ScryfallClient(wait_on_rate_limit=True) as client:
        mgr = BulkDataManager(client)
        print(f"{'type':16} {'remote updated_at':28} {'size':>9}  local copy")
        for item in await mgr.index():
            meta = mgr.local_meta(item["type"])
            if meta is None:
                local = "-"
            elif meta["updated_at"] == item["updated_at"]:
                local = "up to date"
            else:
                local = f"outdated ({meta['updated_at']})"
            print(f"{item['type']:16} {item['updated_at']:28} {_mb(remote_size(item)):>9}  {local}")


async def _bulk_download(bulk_type: str, force: bool) -> None:
    async with ScryfallClient(wait_on_rate_limit=True) as client:
        mgr = BulkDataManager(client)

        def progress(n: int) -> None:
            print(f"\r  downloaded {_mb(n)} of {_mb(mgr.expected_bytes)}", end="", flush=True)

        print(f"Checking {bulk_type}...")
        result = await mgr.download(bulk_type, force=force, progress=progress)
        if result.downloaded:
            print(f"\nSaved {result.path}")
            print(f"  {result.records:,} records, {_mb(result.bytes)}, updated {result.updated_at}")
            if bulk_type == "oracle_cards":
                print("Next: uv run rhysticdb cards import   (updates the local card database)")
        else:
            print(f"Already up to date: {result.path} (updated {result.updated_at})")


PARTS = {"cards": "oracle_cards", "tags": "oracle_tags", "printings": "default_cards"}


def _already_loaded(mgr: BulkDataManager, part: str, db_path=None) -> bool:
    """True if the database already has the data of the downloaded file."""
    updated_at = (mgr.local_meta(PARTS[part]) or {}).get("updated_at")
    conn = db.connect(db_path or settings.db_path)
    try:
        db.init_db(conn)
        return updated_at is not None and updated_at == db.get_state(
            conn, f"{part}_source_updated_at"
        )
    finally:
        conn.close()


def cards_import(
    mgr: BulkDataManager | None = None,
    db_path=None,
    only: str | None = None,
    if_newer: bool = False,
) -> int:
    """Load the downloaded files into the database: everything, or `only` one of PARTS.
    `if_newer` (with `only`) does nothing when the database already has that file's data."""
    mgr = mgr or BulkDataManager()
    if only and if_newer and _already_loaded(mgr, only, db_path):
        print("Already up to date")
        return 0
    if only in ("tags", "printings"):
        if mgr.path(PARTS[only]) is None:
            print(f"Not downloaded yet: uv run rhysticdb bulk download {PARTS[only]}")
            return 1
        (_tags_import if only == "tags" else _printings_import)(mgr, db_path)
        return 0
    meta = mgr.local_meta("oracle_cards")
    if mgr.path("oracle_cards") is None:
        print("No oracle_cards download found. First run:")
        print("  uv run rhysticdb bulk download oracle_cards")
        return 1
    conn = db.connect(db_path or settings.db_path)
    try:
        db.init_db(conn)
        print(f"Importing cards from {mgr.path('oracle_cards').name}...")
        count = cards_repo.import_cards(
            conn, mgr.iter_records("oracle_cards"), (meta or {}).get("updated_at")
        )
    finally:
        conn.close()
    print(f"Imported {count:,} cards into {db_path or settings.db_path}")
    if only:
        return 0
    _tags_import(mgr, db_path)
    _printings_import(mgr, db_path)
    return 0


def _printings_import(mgr: BulkDataManager, db_path=None) -> None:
    """Every printing (for choosing printings and for prices) is optional too."""
    if mgr.path("default_cards") is None:
        print("Tip: to choose printings and see prices also run")
        print("  uv run rhysticdb bulk download default_cards   and then this import again")
        return
    meta = mgr.local_meta("default_cards") or {}
    conn = db.connect(db_path or settings.db_path)
    try:
        db.init_db(conn)
        print("Importing printings and prices (takes a minute)...")
        count = printings_repo.import_printings(
            conn, mgr.iter_records("default_cards"), meta.get("updated_at")
        )
    finally:
        conn.close()
    print(f"Imported {count:,} printings, prices from {meta.get('updated_at', '?')}")


def _tags_import(mgr: BulkDataManager, db_path=None) -> None:
    """Oracle tags are optional: import them when downloaded, otherwise give a hint."""
    if mgr.path("oracle_tags") is None:
        print("Tip: for the deck tag breakdown also run")
        print("  uv run rhysticdb bulk download oracle_tags   and then this import again")
        return
    meta = mgr.local_meta("oracle_tags") or {}
    conn = db.connect(db_path or settings.db_path)
    try:
        db.init_db(conn)
        print("Importing oracle tags...")
        n_tags, n_taggings = tags_repo.import_tags(
            conn, mgr.iter_records("oracle_tags"), meta.get("updated_at")
        )
    finally:
        conn.close()
    print(f"Imported {n_tags:,} tags ({n_taggings:,} card taggings)")


def cards_status(db_path=None) -> None:
    conn = db.connect(db_path or settings.db_path)
    try:
        db.init_db(conn)
        st = cards_repo.status(conn)
        tg = tags_repo.status(conn)
        pr = printings_repo.status(conn)
    finally:
        conn.close()
    if not st["count"]:
        print("The local card database is empty. Run: uv run rhysticdb cards import")
        return
    print(f"{st['count']:,} cards, Scryfall data from {st['source_updated_at'] or '?'}")
    print(f"imported {_age(st['imported_at'])} ago ({st['imported_at']})")
    if tg["count"]:
        print(f"{tg['count']:,} oracle tags, Scryfall data from {tg['source_updated_at'] or '?'}")
    else:
        print("No oracle tags yet: uv run rhysticdb bulk download oracle_tags, then cards import")
    if pr["count"]:
        print(
            f"{pr['count']:,} printings with prices, Scryfall data from {pr['source_updated_at']}"
        )
    else:
        print("No printings yet: uv run rhysticdb bulk download default_cards, then cards import")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="rhysticdb")
    sub = parser.add_subparsers(dest="command", required=True)

    bulk = sub.add_parser("bulk", help="Scryfall bulk data")
    bulk_sub = bulk.add_subparsers(dest="action", required=True)
    bulk_sub.add_parser("list", help="list available bulk files and local status")
    dl = bulk_sub.add_parser("download", help="download a bulk file if it changed")
    dl.add_argument("type", nargs="?", default="oracle_cards")
    dl.add_argument("--force", action="store_true", help="download even if up to date")
    bulk_sub.add_parser("status", help="show local downloads and their age (offline)")
    cl = bulk_sub.add_parser("clean", help="delete downloaded bulk files")
    target = cl.add_mutually_exclusive_group(required=True)
    target.add_argument("type", nargs="?", help="bulk type to delete, e.g. oracle_cards")
    target.add_argument("--all", action="store_true", help="delete every downloaded bulk type")
    cl.add_argument("-y", "--yes", action="store_true", help="don't ask for confirmation")

    cards_p = sub.add_parser("cards", help="local card database")
    cards_sub = cards_p.add_subparsers(dest="action", required=True)
    imp = cards_sub.add_parser(
        "import",
        help="load downloaded cards (and tags and printings, if present) into the database",
    )
    imp.add_argument("--only", choices=sorted(PARTS), help="load just this part")
    imp.add_argument(
        "--if-newer", action="store_true", help="with --only: skip if it is already loaded"
    )
    cards_sub.add_parser("status", help="show what the local card database contains")

    args = parser.parse_args(argv)
    try:
        if args.command == "cards":
            if args.action == "import":
                return cards_import(only=args.only, if_newer=args.if_newer)
            cards_status()
        elif args.action == "list":
            asyncio.run(_bulk_list())
        elif args.action == "download":
            asyncio.run(_bulk_download(args.type, args.force))
        elif args.action == "status":
            bulk_status()
        elif args.action == "clean":
            return bulk_clean(None if args.all else args.type, args.yes)
    except (ScryfallError, ValueError, OSError) as e:
        print(f"\nError: {e}", file=sys.stderr)
        return 1
    except httpx.HTTPError as e:
        print(f"\nNetwork error talking to Scryfall: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
