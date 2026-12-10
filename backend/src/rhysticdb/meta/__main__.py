"""Metagame commands (run from backend/):

  uv run python -m rhysticdb.meta import-topdeck --format modern --days 60
  uv run python -m rhysticdb.meta import-archive --format modern --since 2024-07-01
  uv run python -m rhysticdb.meta status
  uv run python -m rhysticdb.meta suggest --collection 3
  uv run python -m rhysticdb.meta evaluate --format modern
  uv run python -m rhysticdb.meta archetypes --format modern
  uv run python -m rhysticdb.meta winrates --format modern [--archetype ID]

The TopDeck API key goes in backend/.env as RHYSTICDB_TOPDECK_API_KEY=... (git-ignored).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

import httpx
from pydantic_settings import BaseSettings, SettingsConfigDict

from rhysticdb import db
from rhysticdb.analysis import archetypes as arch
from rhysticdb.analysis.embeddings import CardSpace
from rhysticdb.analysis.evaluate import hide_cards_test
from rhysticdb.analysis.features import CardFeatures
from rhysticdb.analysis.model import FormatModel, legal_pool
from rhysticdb.config import settings
from rhysticdb.decks.formats import FORMATS, legality
from rhysticdb.meta import decklistcache
from rhysticdb.meta.importer import ImportStats, import_tournament, load_decks, summary
from rhysticdb.meta.schema import init_meta
from rhysticdb.meta.topdeck import TOPDECK_FORMATS, TopDeckClient, TopDeckError


class MetaSettings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="RHYSTICDB_", env_file=".env", extra="ignore")
    topdeck_api_key: str | None = None


def _connect():
    conn = db.connect(settings.db_path)
    db.init_db(conn)
    init_meta(conn)
    return conn


# import-topdeck --------------------------------------------------------------


async def _import_topdeck(
    fmt: str, days: int, chunk_days: int, min_players: int | None, save_raw: bool = False
) -> int:
    key = MetaSettings().topdeck_api_key
    if not key:
        print(
            "Set RHYSTICDB_TOPDECK_API_KEY in backend/.env (free key: https://topdeck.gg/developers)"
        )
        return 1
    conn = _connect()
    if not conn.execute("SELECT 1 FROM cards LIMIT 1").fetchone():
        print("The local card database is empty. Run: uv run rhysticdb cards import")
        return 1
    total = ImportStats()
    names: dict = {}
    end = datetime.now(timezone.utc)
    start = end - timedelta(days=days)
    windows = []
    while start < end:
        windows.append((start, min(start + timedelta(days=chunk_days), end)))
        start += timedelta(days=chunk_days)
    print(
        f"Fetching {fmt} tournaments from TopDeck.gg in {len(windows)} request(s), "
        f"about {len(windows) * 12.5 / 60:.1f} min (TopDeck allows 5 searches a minute)"
    )
    try:
        async with TopDeckClient(key) as client:
            for a, b in windows:
                tournaments = await client.search(fmt, a, b, participant_min=min_players)
                if save_raw:
                    raw_dir = settings.data_dir / "topdeck_raw"
                    raw_dir.mkdir(parents=True, exist_ok=True)
                    raw = raw_dir / f"{fmt}-{a:%Y%m%d}-{b:%Y%m%d}.json"
                    raw.write_text(json.dumps(tournaments, indent=1), encoding="utf-8")
                    print(f"  saved raw response to {raw}")
                for t in tournaments:
                    total.add(import_tournament(conn, t, name_cache=names))
                print(
                    f"  {a:%Y-%m-%d} to {b:%Y-%m-%d}: {len(tournaments)} tournaments "
                    f"(so far {total.decks_with_lists} decklists, {total.matches} matches)"
                )
    finally:
        conn.close()
    print(
        f"\nImported {total.events} events, {total.decks} entries "
        f"({total.decks_with_lists} with decklists), {total.matches} matches."
    )
    if total.skipped_events:
        print(f"Skipped {total.skipped_events} events in other formats.")
    if total.no_list:
        why = ", ".join(f"{reason}: {n}" for reason, n in total.no_list.most_common())
        print(f"Entries without a usable decklist: {why}")
    if total.unresolved:
        top = ", ".join(f"{n} ({c})" for n, c in total.unresolved.most_common(10))
        print(f"Card names we couldn't match ({len(total.unresolved)} distinct): {top}")
    if total.unknown_sections:
        print(f"Unknown deck sections (please report): {dict(total.unknown_sections)}")
    print("Data provided by TopDeck.gg (https://topdeck.gg)")
    return 0


# import-archive ----------------------------------------------------------------


def _import_archive(fmt: str, since: str | None, old_mtgo: bool, no_download: bool) -> int:
    root = settings.data_dir / "MTGODecklistCache"
    sites = decklistcache.SITES + ((decklistcache.OLD_MTGO,) if old_mtgo else ())
    if not no_download:
        print(f"Downloading {fmt} files from the MTGODecklistCache archive into {root}")
        print("(first time: a minute or two; afterwards only new patterns are fetched)")
        decklistcache.download(root, fmt, sites)
    conn = _connect()
    if not conn.execute("SELECT 1 FROM cards LIMIT 1").fetchone():
        print("The local card database is empty. Run: uv run rhysticdb cards import")
        return 1
    total = ImportStats()
    names: dict = {}
    files = list(decklistcache.iter_files(root, fmt, since, sites))
    if not files:
        print("No matching tournament files found.")
        return 1
    try:
        for n, path in enumerate(files, start=1):
            total.add(decklistcache.import_file(conn, path, root, fmt, names))
            if n % 200 == 0 or n == len(files):
                print(f"  {n}/{len(files)} files, {total.decks_with_lists} decklists")
    finally:
        conn.close()
    print(
        f"\nImported {total.events} events, {total.decks_with_lists} decklists, "
        f"{total.matches} matches."
    )
    if total.unresolved:
        top = ", ".join(f"{n} ({c})" for n, c in total.unresolved.most_common(10))
        print(f"Card names we couldn't match ({len(total.unresolved)} distinct): {top}")
    print("Data: MTGODecklistCache (github.com/Badaro/MTGODecklistCache), for local analysis only")
    return 0


# status ----------------------------------------------------------------------


def _status() -> int:
    conn = _connect()
    rows = summary(conn)
    conn.close()
    if not rows:
        print("No tournament data yet. Run: uv run python -m rhysticdb.meta import-topdeck")
        return 0
    print(f"{'format':10} {'events':>7} {'entries':>8} {'lists':>7} {'matches':>8}  dates")
    for r in rows:
        print(
            f"{r['format']:10} {r['events']:>7} {r['entries']:>8} {r['lists'] or 0:>7} "
            f"{r['matches']:>8}  {r['first']} to {r['last']}"
        )
    return 0


# suggest ---------------------------------------------------------------------


def _suggest(collection_id: int, fmt: str | None, top: int, theme: float = 0.5) -> int:
    conn = _connect()
    try:
        coll = conn.execute("SELECT * FROM collections WHERE id = ?", (collection_id,)).fetchone()
        if coll is None:
            print(f"No deck or cube with id {collection_id}")
            return 1
        fmt = fmt or coll["format"]
        if not fmt:
            print("This deck has no format; pass --format")
            return 1
        mine = {
            r["oracle_id"]: r["quantity"]
            for r in conn.execute(
                "SELECT oracle_id, SUM(quantity) AS quantity FROM collection_cards "
                "WHERE collection_id = ? AND board = 'main' GROUP BY oracle_id",
                (collection_id,),
            )
        }
        model = FormatModel.build(conn, fmt)
        if len(model.decks) < 20:
            print(f"Only {len(model.decks)} {fmt} decklists imported; import more first.")
            return 1
        result = model.analyse(conn, mine, top=top, theme=theme)
        print(f"{coll['name']} ({FORMATS.get(fmt, fmt)}), compared with {result['decks']} "
              f"decklists (model built in {model.built_in:.1f}s)\n")  # fmt: skip
        syn = result["synergy"]
        if syn["synergy"] is not None:
            print(f"Synergy (average NPMI of card pairs, -1..1): {syn['synergy']:.2f} "
                  f"(based on {syn['coverage']:.0%} of pairs)\n")  # fmt: skip
        if result["unplayed"]:
            names = ", ".join(c["name"] for c in result["unplayed"])
            print(f"Not played in any imported deck (no data): {names}\n")
        if result["theme"]:
            print("Theme: " + ", ".join(result["theme"]["features"]))
            print("Core cards: " + ", ".join(c["name"] for c in result["theme"]["core"]) + "\n")
        print(f"Suggested cards ({theme:.0%} theme; ranks among all cards you could add):")
        for s in result["suggestions"]:
            ranks = ""
            if s.get("competitive") is not None:
                ranks = f"competitive top {s['competitive']:>4}%, theme top {s['on_theme']:>4}%; "
            why = ", ".join(s["because"]) or "-"
            print(f"  {s['name']:32} {ranks}in {s['decks']:>5} decks; with {why}")
        report = result["comparison"]
        print(f"\nPer {report['per']} cards, compared with the {len(report['neighbours'])} most "
              f"similar lists (median similarity {report.get('median_similarity')}):")  # fmt: skip
        for r in report["rows"]:
            flag = "  <-- outside typical range" if r["outside"] else ""
            also = f" (also: {', '.join(r['same_as'][:2])})" if r["same_as"] else ""
            print(f"  {(r['label'] + also)[:44]:44} you {r['you']:>5}   typical {r['typical']:>5} "
                  f"({r['low']:g} to {r['high']:g}){flag}")  # fmt: skip
    finally:
        conn.close()
    return 0


# archetypes ------------------------------------------------------------------


def _relabel(fmt: str) -> int:
    conn = _connect()
    try:
        archetypes = arch.relabel(conn, fmt)
    finally:
        conn.close()
    if not archetypes:
        print(f"No archetypes for {fmt} yet: run without --relabel first.")
        return 1
    print(f"Renamed {len(archetypes)} {fmt} archetypes:")
    for a in archetypes:
        print(f"  {a.decks:>6}  {a.label}")
    return 0


def _archetypes(fmt: str, merge_distance: float, min_cluster_size: int | None, show: int) -> int:
    conn = _connect()
    try:
        start = time.monotonic()
        params = arch.Params(merge_distance=merge_distance, min_cluster_size=min_cluster_size)
        print(f"Clustering {fmt} decklists (about a minute for 50k decks)...")
        result = arch.build(conn, fmt, params)
        if not result.archetypes:
            print(f"No archetypes found in {result.decks} {fmt} decklists; import more first.")
            return 1
        arch.save(conn, result)
        feats = CardFeatures(conn, {s["oracle_id"] for a in result.archetypes
                                    for s in a.signature})  # fmt: skip
    finally:
        conn.close()
    other = 1 - len(result.members) / result.decks
    print(
        f"{len(result.archetypes)} archetypes (merged from {result.variants} variants) in "
        f"{result.decks:,} decklists, {other:.1%} left as other, {time.monotonic() - start:.0f}s\n"
    )
    print(f"{'share':>6} {'decks':>6}  archetype")
    for a in result.archetypes[:show]:
        named = set(arch.label_cards([s["oracle_id"] for s in a.signature], feats))
        also = [s["oracle_id"] for s in a.signature if s["oracle_id"] not in named][:3]
        cards = ", ".join(feats.name(c) for c in also)
        print(f"{a.share:>6.1%} {a.decks:>6}  {a.label}  (also {cards})")
    if len(result.archetypes) > show:
        print(f"... and {len(result.archetypes) - show} more (--show to list them)")
    return 0


# winrates --------------------------------------------------------------------


def _winrates(fmt: str, archetype: int | None, top: int, min_games: int) -> int:
    conn = _connect()
    try:
        model = FormatModel.build(conn, fmt)
    finally:
        conn.close()
    wr = model.winrates
    if not wr or not wr.records:
        print(f"No archetypes with Swiss matches for {fmt}. Run: "
              f"uv run python -m rhysticdb.meta archetypes --format {fmt}")  # fmt: skip
        return 1
    if archetype is not None:
        return _card_winrates(model, archetype, top)
    print(f"{fmt} win rates from {len(wr.matches):,} Swiss matches (mirrors left out; "
          "draws = half a win)\n")  # fmt: skip
    print(f"{'id':>5} {'field':>6} {'games':>6} {'win rate':>9} {'95% interval':>14} "
          f"{'vs field':>9}  archetype")  # fmt: skip
    rows = sorted(
        (a for a in wr.records if wr.records[a].games >= min_games),
        key=lambda a: -(wr.expected(a) or 0),
    )
    small = len(wr.records) - len(rows)
    for a in rows[:top]:
        r = wr.archetype(a)
        lo, hi = r["interval"]
        print(f"{a:>5} {r['field_share']:>6.1%} {r['games']:>6} {r['win_rate']:>9.1%} "
              f"{lo:>6.1%} to {hi:<6.1%} {r['expected']:>9.1%}  {model.label(a)}")  # fmt: skip
    if len(rows) > top:
        print(f"... and {len(rows) - top} more (--top to list them)")
    if small:
        print(f"{small} archetypes with fewer than {min_games} games not shown (--min-games)")
    print("\n'vs field' is the Bradley-Terry estimate (accounts for who each archetype played).")
    print("Card win rates for one archetype: --archetype ID")
    return 0


def _card_winrates(model: FormatModel, archetype: int, top: int) -> int:
    wr = model.winrates
    if archetype not in wr.records:
        print(f"No archetype {archetype} with matches; run without --archetype to see the ids")
        return 1
    r = wr.archetype(archetype)
    cards = wr.cards(archetype, model.decks)
    print(f"{model.label(archetype)}: {r['win_rate']:.1%} over {r['games']:,} games\n")
    print("Card effect = win rate of its decks with the card minus without, each compared with")
    print("the archetype in the same month (in points, pulled towards 0):\n")
    print(f"{'effect':>7} {'95% interval':>16} {'in decks':>9}  card")
    for c in cards[:top] + ([] if len(cards) <= 2 * top else [None]) + cards[-top:][::-1]:
        if c is None:
            print("    ...")
            continue
        lo, hi = c["interval"]
        print(f"{c['difference'] * 100:>+6.1f} {lo * 100:>+7.1f} to {hi * 100:<+6.1f} "
              f"{c['share']:>9.0%}  {model.feats.name(c['oracle_id'])}")  # fmt: skip
    return 0


# evaluate --------------------------------------------------------------------


def _evaluate(fmt: str, hide: int, max_test: int, unseen: float, embeddings: bool) -> int:
    conn = _connect()
    try:
        decks = load_decks(conn, fmt)
        if len(decks) < 50:
            print(f"Only {len(decks)} {fmt} decklists; import more for a meaningful test.")
            return 1
        feats = CardFeatures(conn, {c for d in decks.values() for c in d})
        space = colors = None
        if embeddings:
            feats.add(conn, legal_pool(conn, fmt))
            legal = ("legal", "restricted")
            cards = {c: info for c, info in feats.info.items()
                     if legality(info, fmt) in legal and not feats.is_basic_land(c)}  # fmt: skip
            space = CardSpace.build(cards, feats.tags, feats.tag_labels)

            def colors(c: str) -> frozenset:
                return frozenset((feats.info.get(c) or {}).get("color_identity") or ())

        result = hide_cards_test(decks, feats.is_land, hide=hide, max_test=max_test,
                                 space=space, colors=colors, unseen_share=unseen)  # fmt: skip
    finally:
        conn.close()
    if not result["test_decks"]:
        print(f"No test deck has more than {hide} non-land cards; try a smaller --hide.")
        return 1
    what = (f"{result['unseen_cards']} cards treated as never played, only those hidden"
            if unseen else f"{hide} hidden cards each")  # fmt: skip
    print(
        f"Hide-cards test on {fmt}: trained on {result['train_decks']} decks, "
        f"tested {result['test_decks']}, {what}\n"
    )
    names = [k for k in result if isinstance(result[k], dict)]
    keys = list(result["cooccurrence"])
    print(f"{'method':18} " + " ".join(f"{k:>10}" for k in keys))
    for name in names:
        print(f"{name:18} " + " ".join(f"{result[name][k]:>10}" for k in keys))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m rhysticdb.meta")
    sub = parser.add_subparsers(dest="command", required=True)
    imp = sub.add_parser("import-topdeck", help="import tournaments from TopDeck.gg")
    imp.add_argument("--format", default="modern", choices=sorted(TOPDECK_FORMATS))
    imp.add_argument("--days", type=int, default=30, help="how far back (default 30)")
    imp.add_argument("--chunk-days", type=int, default=7, help="days per request (default 7)")
    imp.add_argument("--min-players", type=int, default=None, help="skip smaller events")
    imp.add_argument(
        "--save-raw", action="store_true", help="also save TopDeck's raw JSON in data/"
    )
    arc = sub.add_parser("import-archive", help="import the MTGODecklistCache archive (no key)")
    arc.add_argument("--format", default="modern", choices=sorted(FORMATS))
    arc.add_argument("--since", default="2024-07-01", help="YYYY-MM-DD (default 2024-07-01)")
    arc.add_argument("--old-mtgo", action="store_true", help="also MTGO 2020 to June 2024 (~1 GB)")
    arc.add_argument("--no-download", action="store_true", help="use files already downloaded")
    sub.add_parser("status", help="what tournament data we have")
    sug = sub.add_parser("suggest", help="suggest cards for one of your decks")
    sug.add_argument("--collection", type=int, required=True, help="deck id (see the URL #/c/<id>)")
    sug.add_argument("--format", default=None, help="defaults to the deck's format")
    sug.add_argument("--top", type=int, default=15)
    sug.add_argument(
        "--theme", type=float, default=0.5,
        help="0 = competitive fit only, 1 = the deck's theme only (default 0.5)",
    )  # fmt: skip
    ev = sub.add_parser("evaluate", help="hide-cards test of the suggestions")
    ev.add_argument("--format", default="modern")
    ev.add_argument("--hide", type=int, default=3)
    ev.add_argument("--max-test", type=int, default=2000, help="test decks to use (default 2000)")
    ev.add_argument("--embeddings", action="store_true", help="also test the embedding methods")
    ev.add_argument(
        "--unseen", type=float, default=0.0,
        help="share of cards to treat as never played (e.g. 0.1), the niche-deck case",
    )  # fmt: skip
    ar = sub.add_parser("archetypes", help="find archetypes by clustering decklists")
    ar.add_argument("--format", default="modern", choices=sorted(FORMATS))
    ar.add_argument(
        "--merge-distance", type=float, default=0.5,
        help="merge variants closer than this (0 to 1, default 0.5; lower = more archetypes)",
    )  # fmt: skip
    ar.add_argument("--min-cluster-size", type=int, default=None, help="default: 0.25%% of decks")
    ar.add_argument("--show", type=int, default=30, help="archetypes to list (default 30)")
    ar.add_argument(
        "--relabel", action="store_true",
        help="only recompute playstyles and names of the stored archetypes (fast)",
    )  # fmt: skip
    wrp = sub.add_parser("winrates", help="archetype and card win rates (Swiss rounds)")
    wrp.add_argument("--format", default="modern", choices=sorted(FORMATS))
    wrp.add_argument("--archetype", type=int, default=None, help="card win rates for this id")
    wrp.add_argument("--top", type=int, default=25, help="rows to list (default 25)")
    wrp.add_argument("--min-games", type=int, default=200, help="hide smaller (default 200)")
    args = parser.parse_args(argv)
    try:
        if args.command == "import-topdeck":
            return asyncio.run(
                _import_topdeck(
                    args.format, args.days, args.chunk_days, args.min_players, args.save_raw
                )
            )
        if args.command == "import-archive":
            return _import_archive(args.format, args.since, args.old_mtgo, args.no_download)
        if args.command == "status":
            return _status()
        if args.command == "suggest":
            return _suggest(args.collection, args.format, args.top, args.theme)
        if args.command == "winrates":
            return _winrates(args.format, args.archetype, args.top, args.min_games)
        if args.command == "archetypes" and args.relabel:
            return _relabel(args.format)
        if args.command == "archetypes":
            return _archetypes(args.format, args.merge_distance, args.min_cluster_size, args.show)
        return _evaluate(args.format, args.hide, args.max_test, args.unseen, args.embeddings)
    except TopDeckError as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1
    except httpx.HTTPError as e:
        print(f"Network error talking to TopDeck: {e}", file=sys.stderr)
        return 1
    except (RuntimeError, subprocess.CalledProcessError) as e:
        print(f"Error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
