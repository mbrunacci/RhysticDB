"""Decks and cubes ("collections"): create, edit, import/export, validate.

All functions take an open sqlite3 connection and commit their own changes.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone

from rhysticdb.cards import printings
from rhysticdb.cards import repo as cards
from rhysticdb.db import get_state, set_state
from rhysticdb.decks.formats import FORMATS, check_addable, validate
from rhysticdb.decks.parser import parse_list
from rhysticdb.decks.stats import deck_stats

KINDS = ("deck", "cube")
BOARDS = {"deck": ("main", "side", "maybe"), "cube": ("main", "maybe")}
ACTIVE_KEY = "active_collection_id"
UPDATABLE = ("name", "format", "description", "under_construction")


class NotFound(Exception):
    pass


class InvalidRequest(Exception):
    pass


class CardNotAllowed(Exception):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _check_format(fmt: str | None) -> str | None:
    if fmt in (None, ""):
        return None
    if fmt not in FORMATS:
        raise InvalidRequest(f"Unknown format {fmt!r}. Supported: {', '.join(FORMATS)}")
    return fmt


def _check_board(kind: str, board: str) -> None:
    if board not in BOARDS[kind]:
        raise InvalidRequest(
            f"A {kind} has no {board!r} board. Use one of: {', '.join(BOARDS[kind])}"
        )


def _touch(conn: sqlite3.Connection, collection_id: int) -> None:
    conn.execute("UPDATE collections SET updated_at = ? WHERE id = ?", (_now(), collection_id))


def _row(conn: sqlite3.Connection, collection_id: int) -> dict:
    row = conn.execute("SELECT * FROM collections WHERE id = ?", (collection_id,)).fetchone()
    if row is None:
        raise NotFound(f"No deck or cube with id {collection_id}")
    out = dict(row)
    out["under_construction"] = bool(out["under_construction"])
    out["active"] = get_active_id(conn) == collection_id
    return out


# Collections ---------------------------------------------------------------


def list_collections(conn: sqlite3.Connection, kind: str | None = None) -> list[dict]:
    active = get_active_id(conn)
    q = """SELECT c.*,
                  COALESCE(SUM(CASE WHEN cc.board = 'main' THEN cc.quantity END), 0) AS main_count,
                  COALESCE(SUM(CASE WHEN cc.board = 'side' THEN cc.quantity END), 0) AS side_count
           FROM collections c LEFT JOIN collection_cards cc ON cc.collection_id = c.id
           {where} GROUP BY c.id ORDER BY c.updated_at DESC, c.id DESC"""
    rows = conn.execute(q.format(where="WHERE c.kind = ?" if kind else ""), (kind,) if kind else ())
    out = []
    for r in rows:
        d = dict(r)
        d["under_construction"] = bool(d["under_construction"])
        d["active"] = d["id"] == active
        out.append(d)
    return out


def create(
    conn: sqlite3.Connection,
    kind: str,
    name: str,
    format: str | None = None,
    description: str = "",
    under_construction: bool = False,
) -> dict:
    if kind not in KINDS:
        raise InvalidRequest(f"kind must be one of {KINDS}")
    if not name.strip():
        raise InvalidRequest("Name cannot be empty")
    fmt = _check_format(format)
    now = _now()
    with conn:
        cur = conn.execute(
            "INSERT INTO collections (kind, name, format, description, under_construction, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (kind, name.strip(), fmt, description, int(under_construction), now, now),
        )
        new_id = cur.lastrowid
        if under_construction:
            set_state(conn, ACTIVE_KEY, str(new_id))
    return _row(conn, new_id)


def get(conn: sqlite3.Connection, collection_id: int) -> dict:
    return _row(conn, collection_id)


def update(conn: sqlite3.Connection, collection_id: int, **changes) -> dict:
    current = _row(conn, collection_id)
    unknown = set(changes) - set(UPDATABLE)
    if unknown:
        raise InvalidRequest(f"Cannot update: {', '.join(sorted(unknown))}")
    if "format" in changes:
        changes["format"] = _check_format(changes["format"])
    if "name" in changes and not (changes["name"] or "").strip():
        raise InvalidRequest("Name cannot be empty")
    with conn:
        for key, value in changes.items():
            if key == "under_construction":
                value = int(bool(value))
            conn.execute(f"UPDATE collections SET {key} = ? WHERE id = ?", (value, collection_id))
        _touch(conn, collection_id)
        uc = changes.get("under_construction")
        if uc is True and not current["under_construction"]:
            set_state(conn, ACTIVE_KEY, str(collection_id))  # starting work makes it active
        elif uc is False and current["active"]:
            set_state(conn, ACTIVE_KEY, None)
    return _row(conn, collection_id)


def delete(conn: sqlite3.Connection, collection_id: int) -> None:
    _row(conn, collection_id)
    with conn:
        if get_active_id(conn) == collection_id:
            set_state(conn, ACTIVE_KEY, None)
        conn.execute("DELETE FROM collections WHERE id = ?", (collection_id,))


def duplicate(conn: sqlite3.Connection, collection_id: int, name: str | None = None) -> dict:
    """Copy a deck or cube with all its cards. The copy starts as not under construction."""
    src = _row(conn, collection_id)
    new_name = (name or "").strip() or f"{src['name']} (copy)"
    now = _now()
    with conn:
        cur = conn.execute(
            "INSERT INTO collections (kind, name, format, description, under_construction, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, 0, ?, ?)",
            (src["kind"], new_name, src["format"], src["description"], now, now),
        )
        new_id = cur.lastrowid
        conn.execute(
            "INSERT INTO collection_cards "
            "(collection_id, oracle_id, board, quantity, tag, printing_id) "
            "SELECT ?, oracle_id, board, quantity, tag, printing_id FROM collection_cards "
            "WHERE collection_id = ?",
            (new_id, collection_id),
        )
    return _row(conn, new_id)


# Active ("under construction") collection ------------------------------------


def get_active_id(conn: sqlite3.Connection) -> int | None:
    value = get_state(conn, ACTIVE_KEY)
    return int(value) if value else None


def set_active(conn: sqlite3.Connection, collection_id: int | None) -> dict | None:
    """Make a collection the target for 'add card' from search. It gets marked as under
    construction if it wasn't already. None clears the active collection."""
    if collection_id is None:
        with conn:
            set_state(conn, ACTIVE_KEY, None)
        return None
    _row(conn, collection_id)
    with conn:
        conn.execute("UPDATE collections SET under_construction = 1 WHERE id = ?", (collection_id,))
        set_state(conn, ACTIVE_KEY, str(collection_id))
    return _row(conn, collection_id)


# Cards in a collection -------------------------------------------------------


def detail(conn: sqlite3.Connection, collection_id: int) -> dict:
    """Collection with its cards (full card info), board counts and validation issues."""
    info = _row(conn, collection_id)
    entries = conn.execute(
        "SELECT oracle_id, board, quantity, tag, printing_id FROM collection_cards "
        "WHERE collection_id = ?",
        (collection_id,),
    ).fetchall()
    card_info = cards.get_cards(conn, (e["oracle_id"] for e in entries))
    has_printings = printings.available(conn)
    prints = printings.for_cards(conn, card_info) if has_printings else {}
    basics = printings.basic_defaults(conn) if has_printings else {}
    rows = []
    for e in entries:
        card = card_info.get(e["oracle_id"]) or {
            "oracle_id": e["oracle_id"], "name": f"Unknown card {e['oracle_id']}",
            "type_line": "", "oracle_text": "", "legalities": {}, "colors": [],
            "color_identity": [], "keywords": [], "cmc": 0, "mana_cost": "",
        }  # fmt: skip
        row = {**card, "board": e["board"], "quantity": e["quantity"], "tag": e["tag"]}
        if has_printings:
            _add_printing(
                row,
                prints.get(e["oracle_id"], []),
                e["printing_id"],
                basics.get(e["oracle_id"]),
            )
        rows.append(row)
    rows.sort(key=lambda r: (r.get("cmc") or 0, r["name"]))
    counts = {b: 0 for b in BOARDS[info["kind"]]}
    for r in rows:
        counts[r["board"]] = counts.get(r["board"], 0) + r["quantity"]
    issues = [i.as_dict() for i in validate(info["kind"], info["format"], rows)]
    stats = deck_stats(rows)
    out = {**info, "cards": rows, "counts": counts, "issues": issues, "stats": stats}
    out["printings"] = has_printings
    if has_printings:
        out["prices"] = _deck_prices(rows, get_state(conn, "printings_source_updated_at"))
    return out


def _add_printing(
    row: dict, card_prints: list[dict], printing_id: str | None, default_id: str | None = None
) -> None:
    """Show the chosen printing (picture, set) and add prices: the chosen printing's, or the
    cheapest printing's when none is chosen. Prices take the cheapest finish (foil or not).
    `default_id` is the user's default for a basic land, for decks that didn't choose one."""
    by_id = {p["id"]: p for p in card_prints}
    chosen = by_id.get(printing_id) or by_id.get(default_id)
    row["printing_count"] = len(card_prints)
    row["printing"] = None
    if chosen:
        row["printing"] = {
            k: chosen[k]
            for k in ("id", "set_code", "set_name", "collector_number", "released_at", "finishes")
        }
        row["printing"]["is_default"] = chosen["id"] != printing_id
        for k in ("image_normal", "image_small", "image_back", "set_name", "artist", "rarity"):
            row[k] = chosen[k]
        row["prices"] = chosen["prices"]
    else:
        row["prices"] = {
            cur: min((v for p in card_prints if (v := p["prices"][cur]) is not None), default=None)
            for cur in printings.CURRENCIES
        }


def _deck_prices(rows: list[dict], updated_at: str | None) -> dict:
    """Total price of the main deck and sideboard (cube: the whole cube) per currency."""
    counted = [r for r in rows if r["board"] in ("main", "side")]
    totals: dict = {}
    for cur in printings.CURRENCIES:
        totals[cur] = round(
            sum(r["quantity"] * r["prices"][cur] for r in counted if r["prices"][cur] is not None),
            2,
        )
        totals[f"{cur}_missing"] = sum(
            r["quantity"] for r in counted if r["prices"][cur] is None
        )  # copies without a price
    totals["updated_at"] = updated_at
    return totals


def _resolve(conn: sqlite3.Connection, oracle_id: str | None, name: str | None) -> dict:
    if oracle_id:
        card = cards.get_card(conn, oracle_id)
    elif name:
        found = cards.find_by_name(conn, name)
        card = cards.get_card(conn, found) if found else None
    else:
        raise InvalidRequest("Give either oracle_id or name")
    if card is None:
        what = oracle_id or name
        hint = " Is the local card database imported? (uv run rhysticdb cards import)"
        raise NotFound(f"Card {what!r} not found in the local card database.{hint}")
    return card


def add_card(
    conn: sqlite3.Connection,
    collection_id: int,
    oracle_id: str | None = None,
    name: str | None = None,
    board: str = "main",
    quantity: int = 1,
) -> dict:
    """Add copies of a card (increments if already there). Respects the format."""
    info = _row(conn, collection_id)
    _check_board(info["kind"], board)
    if quantity < 1:
        raise InvalidRequest("Quantity must be at least 1")
    card = _resolve(conn, oracle_id, name)
    if reason := check_addable(card, info["format"]):
        raise CardNotAllowed(reason)
    with conn:
        conn.execute(
            "INSERT INTO collection_cards (collection_id, oracle_id, board, quantity) "
            "VALUES (?, ?, ?, ?) ON CONFLICT(collection_id, oracle_id, board) "
            "DO UPDATE SET quantity = quantity + excluded.quantity",
            (collection_id, card["oracle_id"], board, quantity),
        )
        _touch(conn, collection_id)
    return {"oracle_id": card["oracle_id"], "name": card["name"], "board": board}


def set_card(
    conn: sqlite3.Connection,
    collection_id: int,
    oracle_id: str,
    board: str,
    quantity: int | None = None,
    new_board: str | None = None,
    tag: str | None = None,
    printing_id: str | None = None,
) -> None:
    """Change the quantity of a card (0 removes it), move it to another board, set its
    custom tag and/or choose its printing ("" clears tag or printing). Both move with it."""
    info = _row(conn, collection_id)
    _check_board(info["kind"], board)
    row = conn.execute(
        "SELECT quantity, tag, printing_id FROM collection_cards "
        "WHERE collection_id = ? AND oracle_id = ? "
        "AND board = ?",
        (collection_id, oracle_id, board),
    ).fetchone()
    if row is None:
        raise NotFound("That card is not in this board")
    qty = row["quantity"] if quantity is None else quantity
    if qty < 0:
        raise InvalidRequest("Quantity cannot be negative")
    target = new_board or board
    _check_board(info["kind"], target)
    new_tag = row["tag"] if tag is None else (" ".join(tag.split())[:40] or None)
    new_printing = row["printing_id"] if printing_id is None else (printing_id or None)
    if new_printing and new_printing != row["printing_id"]:
        chosen = printings.get(conn, new_printing)
        if chosen is None or chosen["oracle_id"] != oracle_id:
            raise InvalidRequest("That printing is not a printing of this card")
    with conn:
        conn.execute(
            "DELETE FROM collection_cards WHERE collection_id = ? AND oracle_id = ? AND board = ?",
            (collection_id, oracle_id, board),
        )
        if qty > 0:
            conn.execute(
                "INSERT INTO collection_cards "
                "(collection_id, oracle_id, board, quantity, tag, printing_id) "
                "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(collection_id, oracle_id, board) "
                "DO UPDATE SET quantity = quantity + excluded.quantity, "
                "tag = COALESCE(tag, excluded.tag), "
                "printing_id = COALESCE(printing_id, excluded.printing_id)",
                (collection_id, oracle_id, target, qty, new_tag, new_printing),
            )
        _touch(conn, collection_id)


def remove_card(conn: sqlite3.Connection, collection_id: int, oracle_id: str, board: str) -> None:
    set_card(conn, collection_id, oracle_id, board, quantity=0)


# Import / export -------------------------------------------------------------


@dataclass
class ImportReport:
    added: int = 0  # number of cards (copies) added
    unresolved: list[dict] = field(default_factory=list)  # names we couldn't match
    rejected: list[dict] = field(default_factory=list)  # not legal in the format
    unparsed: list[dict] = field(default_factory=list)  # lines we couldn't read

    def as_dict(self) -> dict:
        return self.__dict__.copy()


def import_text(
    conn: sqlite3.Connection, collection_id: int, text: str, replace: bool = False
) -> ImportReport:
    """Add a pasted list. Unknown and illegal cards are skipped and reported."""
    info = _row(conn, collection_id)
    parsed = parse_list(text)
    report = ImportReport(unparsed=[{"line": n, "text": t} for n, t in parsed.errors])

    to_add: dict[tuple[str, str], int] = {}
    chosen: dict[tuple[str, str], str] = {}  # printings named in the list ("(2X2) 117")
    has_printings = printings.available(conn)
    for entry in parsed.entries:
        board = entry.board if entry.board in BOARDS[info["kind"]] else "main"
        oracle_id = cards.find_by_name(conn, entry.name)
        if oracle_id is None:
            report.unresolved.append(
                {
                    "line": entry.line,
                    "name": entry.name,
                    "suggestions": cards.suggest(conn, entry.name),
                }
            )
            continue
        card = cards.get_card(conn, oracle_id)
        if reason := check_addable(card, info["format"]):
            report.rejected.append({"line": entry.line, "name": card["name"], "reason": reason})
            continue
        to_add[(oracle_id, board)] = to_add.get((oracle_id, board), 0) + entry.quantity
        if entry.set_code and has_printings and (oracle_id, board) not in chosen:
            found = printings.find(conn, oracle_id, entry.set_code, entry.collector_number)
            if found:
                chosen[(oracle_id, board)] = found

    with conn:
        if replace:
            conn.execute("DELETE FROM collection_cards WHERE collection_id = ?", (collection_id,))
        for (oracle_id, board), qty in to_add.items():
            conn.execute(
                "INSERT INTO collection_cards "
                "(collection_id, oracle_id, board, quantity, printing_id) "
                "VALUES (?, ?, ?, ?, ?) ON CONFLICT(collection_id, oracle_id, board) "
                "DO UPDATE SET quantity = quantity + excluded.quantity, "
                "printing_id = COALESCE(printing_id, excluded.printing_id)",
                (collection_id, oracle_id, board, qty, chosen.get((oracle_id, board))),
            )
            report.added += qty
        _touch(conn, collection_id)
    return report


def export_text(conn: sqlite3.Connection, collection_id: int) -> str:
    """Plain text list that parse_list() reads back (and most other tools accept).
    A chosen printing is written the Arena/Moxfield way: "4 Lightning Bolt (2X2) 117"."""
    d = detail(conn, collection_id)

    def line(r: dict) -> str:
        p = r.get("printing")
        where = f" ({p['set_code']}) {p['collector_number']}" if p else ""
        return f"{r['quantity']} {r['name']}{where}"

    sections = []
    for board, header in (("main", None), ("side", "Sideboard"), ("maybe", "Maybeboard")):
        lines = [line(r) for r in sorted(d["cards"], key=lambda r: r["name"])
                 if r["board"] == board]  # fmt: skip
        if lines:
            sections.append(([header] if header else []) + lines)
    return "\n\n".join("\n".join(s) for s in sections) + ("\n" if sections else "")


def card_db_ready(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM cards LIMIT 1").fetchone() is not None
