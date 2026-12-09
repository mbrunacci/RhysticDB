"""Turn tournament JSON (TopDeck.gg shape) into rows in the meta_* tables.

Decklists come in a few shapes, and TopDeck's docs don't pin the per-card format down,
so we accept all of these and report what we couldn't read:
  * deckObj: {"Mainboard": {"Lightning Bolt": {"count": 4, "id": ...}}, "Sideboard": {...}}
             (values may also be plain numbers, or lists of {"name", "count"})
  * decklist text: "~~Mainboard~~\\n4 Lightning Bolt\\n~~Sideboard~~\\n2 Duress" (or any format
             our paste parser reads); a decklist that is only a URL is skipped
Card names are matched with the local card database (run `rhysticdb cards import` first).
"""

from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone

from rhysticdb.cards import repo as cards
from rhysticdb.decks.formats import FORMATS
from rhysticdb.decks.parser import parse_list

SECTION_BOARDS = {
    "mainboard": "main",
    "main": "main",
    "maindeck": "main",
    "deck": "main",
    "commanders": "main",
    "companion": "side",
    "sideboard": "side",
    "side": "side",
}
# deckObj keys that hold information about the deck, not cards (e.g. TopDeck's "metadata":
# {"game", "format", "importedFrom"}). Skipped without being reported as unknown.
NON_CARD_SECTIONS = {"metadata"}
TILDE_HEADER = re.compile(r"^\s*~~\s*(.*?)\s*~~\s*$", re.M)


@dataclass
class ImportStats:
    events: int = 0
    skipped_events: int = 0
    decks: int = 0
    decks_with_lists: int = 0
    matches: int = 0
    unresolved: Counter = field(default_factory=Counter)
    unknown_sections: Counter = field(default_factory=Counter)
    no_list: Counter = field(default_factory=Counter)  # why entries have no decklist

    def add(self, other: ImportStats) -> None:
        for name in ("events", "skipped_events", "decks", "decks_with_lists", "matches"):
            setattr(self, name, getattr(self, name) + getattr(other, name))
        self.unresolved.update(other.unresolved)
        self.unknown_sections.update(other.unknown_sections)
        self.no_list.update(other.no_list)


# Decklist parsing ------------------------------------------------------------


def cards_from_deckobj(obj: dict, stats: ImportStats | None = None) -> list[tuple[str, int, str]]:
    """[(name, quantity, board)] from a structured deck object."""
    out = []
    for section, entries in (obj or {}).items():
        key = str(section).strip().lower()
        if key in NON_CARD_SECTIONS:
            continue
        board = SECTION_BOARDS.get(key)
        if board is None:
            if stats is not None and entries:
                stats.unknown_sections[str(section)] += 1
            continue
        if isinstance(entries, dict):
            items = entries.items()
        elif isinstance(entries, list):
            items = [(e.get("name"), e) for e in entries if isinstance(e, dict)]
        else:
            continue
        for name, value in items:
            qty = value.get("count", value.get("quantity", 1)) if isinstance(value, dict) else value
            try:
                qty = int(qty)
            except (TypeError, ValueError):
                continue
            if name and qty > 0:
                out.append((str(name), qty, board))
    return out


def cards_from_text(text: str) -> list[tuple[str, int, str]]:
    if not text or text.strip().lower().startswith(("http://", "https://")):
        return []
    text = TILDE_HEADER.sub(lambda m: m.group(1), text)
    parsed = parse_list(text)
    return [(e.name, e.quantity, "side" if e.board == "side" else "main") for e in parsed.entries
            if e.board in ("main", "side")]  # fmt: skip


def resolve(
    conn: sqlite3.Connection, entries: list[tuple[str, int, str]], cache: dict
) -> tuple[dict[tuple[str, str], int], list[str]]:
    """Names to {(oracle_id, board): qty} plus the names we could not match."""
    out: dict[tuple[str, str], int] = {}
    missing = []
    for name, qty, board in entries:
        name = name.replace(" && ", " // ")  # some sources write double-faced cards with &&
        if name not in cache:
            cache[name] = cards.find_by_name(conn, name)
        oid = cache[name]
        if oid is None:
            missing.append(name)
            continue
        out[(oid, board)] = out.get((oid, board), 0) + qty
    return out, missing


# Tournaments -----------------------------------------------------------------


def _player_key(p: dict) -> str | None:
    return str(p.get("id") or p.get("name") or "") or None


def _iso_date(value) -> str | None:
    if value in (None, ""):
        return None
    try:
        return datetime.fromtimestamp(float(value), tz=timezone.utc).date().isoformat()
    except (TypeError, ValueError, OverflowError):
        return str(value)[:10]


def import_tournament(
    conn: sqlite3.Connection, t: dict, source: str = "topdeck", name_cache: dict | None = None
) -> ImportStats:
    """Insert (or replace) one tournament. Idempotent: importing it again replaces it."""
    stats = ImportStats()
    name_cache = {} if name_cache is None else name_cache
    fmt = str(t.get("format") or "").strip().lower()
    tid = t.get("TID") or t.get("id")
    if fmt not in FORMATS or not tid:
        stats.skipped_events += 1
        return stats

    # Players: standings first (record, standing, maybe a list), then lists seen in rounds.
    players: dict[str, dict] = {}
    for pos, s in enumerate(t.get("standings") or [], start=1):
        key = _player_key(s)
        if key is None:
            continue
        p = players.setdefault(key, {"id": s.get("id"), "name": s.get("name"), "entries": None})
        p["standing"] = s.get("standing", pos)
        p["wins"] = s.get("winsSwiss", s.get("wins"))
        p["losses"] = s.get("lossesSwiss", s.get("losses"))
        p["draws"] = s.get("draws")
        p["archetype"] = s.get("archetype")
        _take_list(p, s, stats)
    for rnd in t.get("rounds") or []:
        for table in rnd.get("tables") or []:
            for rp in table.get("players") or []:
                key = _player_key(rp)
                if key is None:
                    continue
                p = players.setdefault(
                    key, {"id": rp.get("id"), "name": rp.get("name"), "entries": None}
                )
                p.setdefault("archetype", rp.get("archetype"))
                _take_list(p, rp, stats)

    with conn:
        conn.execute(
            "DELETE FROM meta_events WHERE source = ? AND source_id = ?", (source, str(tid))
        )
        event_id = conn.execute(
            "INSERT INTO meta_events (source, source_id, name, format, start_date, players, "
            "swiss_rounds, top_cut, imported_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (source, str(tid), t.get("tournamentName"), fmt, _iso_date(t.get("startDate")),
             len(players) or None, t.get("swissNum"), t.get("topCut"),
             datetime.now(timezone.utc).isoformat(timespec="seconds")),
        ).lastrowid  # fmt: skip

        deck_ids: dict[str, int] = {}
        for key, p in players.items():
            resolved, missing = ({}, [])
            if p["entries"]:
                resolved, missing = resolve(conn, p["entries"], name_cache)
                stats.unresolved.update(missing)
            deck_id = conn.execute(
                "INSERT INTO meta_decks (event_id, player_id, player_name, archetype, standing, "
                "wins, losses, draws, has_list, unresolved) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (event_id, p.get("id"), p.get("name"), p.get("archetype"), p.get("standing"),
                 p.get("wins"), p.get("losses"), p.get("draws"), int(bool(resolved)),
                 json.dumps(missing) if missing else None),
            ).lastrowid  # fmt: skip
            conn.executemany(
                "INSERT INTO meta_deck_cards (deck_id, oracle_id, board, quantity) "
                "VALUES (?, ?, ?, ?)",
                [(deck_id, oid, board, qty) for (oid, board), qty in resolved.items()],
            )
            deck_ids[key] = deck_id
            stats.decks += 1
            stats.decks_with_lists += int(bool(resolved))
            if not resolved:
                stats.no_list[p.get("no_list_reason") or "cards not recognised"] += 1

        for rnd in t.get("rounds") or []:
            label = str(rnd.get("round"))
            playoff = not label.isdigit()
            for table in rnd.get("tables") or []:
                row = _match_row(table, deck_ids)
                if row is None:
                    continue
                conn.execute(
                    "INSERT INTO meta_matches (event_id, round, is_playoff, deck_a, deck_b, "
                    "result, games_a, games_b) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (event_id, label, int(playoff), *row),
                )
                stats.matches += 1
    stats.events += 1
    return stats


def _take_list(p: dict, source: dict, stats: ImportStats) -> None:
    if p.get("entries"):
        return
    entries = cards_from_deckobj(source.get("deckObj") or {}, stats)
    text = source.get("decklist")
    if not entries and isinstance(text, str):
        entries = cards_from_text(text)
    if entries:
        p["entries"] = entries
        p.pop("no_list_reason", None)
    elif isinstance(text, str) and text.strip().lower().startswith(("http://", "https://")):
        p["no_list_reason"] = "only a link to a decklist site"
    elif source.get("deckObj") or (isinstance(text, str) and text.strip()):
        p["no_list_reason"] = "list in a format we don't read yet"
    else:
        p.setdefault("no_list_reason", "no list shared")


def _match_row(table: dict, deck_ids: dict[str, int]):
    """(deck_a, deck_b, result, games_a, games_b) for a completed 1v1 match, else None."""
    ps = table.get("players") or []
    if (
        len(ps) != 2
        or table.get("status") not in (None, "Completed")
        or table.get("table") == "Byes"
    ):
        return None
    a, b = (_player_key(p) for p in ps)
    winner = table.get("winner_id") or table.get("winner")
    if winner in (None, ""):
        return None
    if winner == "Draw":
        result = "draw"
    elif winner in (ps[0].get("id"), ps[0].get("name")):
        result = "a"
    elif winner in (ps[1].get("id"), ps[1].get("name")):
        result = "b"
    else:
        return None
    wg, lg = table.get("winner_games"), table.get("loser_games")
    games_a, games_b = (wg, lg) if result == "a" else (lg, wg) if result == "b" else (None, None)
    return deck_ids.get(a), deck_ids.get(b), result, games_a, games_b


# Reading back ----------------------------------------------------------------


def load_decks(
    conn: sqlite3.Connection,
    fmt: str,
    boards: tuple[str, ...] = ("main",),
    since: str | None = None,
) -> dict[int, dict[str, int]]:
    """{deck_id: {oracle_id: copies}} for every imported deck with a list in a format."""
    marks = ",".join("?" * len(boards))
    q = f"""SELECT d.id, c.oracle_id, SUM(c.quantity) AS qty
            FROM meta_decks d JOIN meta_events e ON e.id = d.event_id
            JOIN meta_deck_cards c ON c.deck_id = d.id
            WHERE e.format = ? AND d.has_list = 1 AND c.board IN ({marks})
              AND (? IS NULL OR e.start_date >= ?)
            GROUP BY d.id, c.oracle_id"""
    out: dict[int, dict[str, int]] = {}
    for r in conn.execute(q, (fmt, *boards, since, since)):
        out.setdefault(r["id"], {})[r["oracle_id"]] = r["qty"]
    return out


def summary(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """SELECT e.format, COUNT(DISTINCT e.id) AS events, COUNT(d.id) AS entries,
                  SUM(d.has_list) AS lists, MIN(e.start_date) AS first, MAX(e.start_date) AS last,
                  (SELECT COUNT(*) FROM meta_matches m JOIN meta_events e2 ON e2.id = m.event_id
                   WHERE e2.format = e.format) AS matches
           FROM meta_events e LEFT JOIN meta_decks d ON d.event_id = e.id
           GROUP BY e.format ORDER BY e.format"""
    ).fetchall()
    return [dict(r) for r in rows]
