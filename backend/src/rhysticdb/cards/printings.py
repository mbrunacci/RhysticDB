"""Every paper printing of every card, with images and prices (optional data).

Comes from Scryfall's `default_cards` bulk file (every printing in English, or in its only
language), about 120,000 printings. It is optional: without it the app shows one printing per
card (from `oracle_cards`) and no prices. Get it with

    uv run rhysticdb bulk download default_cards
    uv run rhysticdb cards import

Decks always count cards by `oracle_id`; a chosen printing (collection_cards.printing_id, the
Scryfall id of the printing) only changes the picture, the set code in exports and the price.

Prices are Scryfall's daily snapshot (TCGplayer for USD, Cardmarket for EUR, Cardhoarder for
MTGO tix), so they are as fresh as the last download. Scryfall's advice is to treat prices
older than a day as out of date, so the app shows when they are from.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from datetime import datetime, timezone

from rhysticdb.db import get_state, set_state

# Same as cards.repo.EXCLUDED_LAYOUTS: no tokens, emblems or art cards.
EXCLUDED_LAYOUTS = {"token", "double_faced_token", "emblem", "art_series"}

CURRENCIES = {
    # currency: the price fields of one printing, one per finish (nonfoil, foil, etched)
    "usd": ("usd", "usd_foil", "usd_etched"),
    "eur": ("eur", "eur_foil", "eur_etched"),
    "tix": ("tix",),
}
PRICE_FIELDS = tuple(f for fields in CURRENCIES.values() for f in fields)

COLUMNS = (
    "id", "oracle_id", "set_code", "set_name", "collector_number", "released_at", "rarity",
    "artist", "finishes", "promo", "image_normal", "image_small", "image_back", "scryfall_uri",
    *PRICE_FIELDS,
)  # fmt: skip


def _price(value) -> float | None:
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _row(card: dict) -> tuple | None:
    """The table row for one printing, or None if it is not a paper card we keep."""
    if card.get("object") not in (None, "card") or card.get("layout") in EXCLUDED_LAYOUTS:
        return None
    if card.get("digital") or card.get("oversized"):
        return None  # Arena/MTGO-only printings and oversized cards can't go in a paper deck
    faces = card.get("card_faces") or []
    oracle_id = card.get("oracle_id") or (faces[0].get("oracle_id") if faces else None)
    if not oracle_id or not card.get("id"):
        return None
    images = card.get("image_uris") or (faces[0].get("image_uris") if faces else None) or {}
    back = (faces[1].get("image_uris") or {}).get("normal") if len(faces) > 1 else None
    prices = card.get("prices") or {}
    return (
        card["id"],
        oracle_id,
        (card.get("set") or "").upper(),
        card.get("set_name"),
        card.get("collector_number"),
        card.get("released_at"),
        card.get("rarity"),
        card.get("artist"),
        json.dumps(card.get("finishes") or []),
        int(bool(card.get("promo"))),
        images.get("normal"),
        images.get("small"),
        back,
        card.get("scryfall_uri"),
        *(_price(prices.get(f)) for f in PRICE_FIELDS),
    )


def import_printings(
    conn: sqlite3.Connection, records: Iterable[dict], source_updated_at: str | None = None
) -> int:
    """Replace the printings table with a `default_cards` bulk file. Returns the row count.

    Scryfall ids never change, so printings chosen in decks keep pointing at the same card."""
    sql = f"INSERT OR REPLACE INTO printings ({', '.join(COLUMNS)}) VALUES ({', '.join('?' * len(COLUMNS))})"  # noqa: E501
    count = 0
    batch: list[tuple] = []
    with conn:
        conn.execute("DELETE FROM printings")
        for card in records:
            row = _row(card)
            if row is None:
                continue
            batch.append(row)
            if len(batch) >= 5000:
                conn.executemany(sql, batch)
                count += len(batch)
                batch.clear()
        conn.executemany(sql, batch)
        count += len(batch)
        set_state(conn, "printings_source_updated_at", source_updated_at)
        set_state(conn, "printings_imported_at", datetime.now(timezone.utc).isoformat())
        set_state(conn, "printings_count", str(count))
    return count


def _to_dict(row: sqlite3.Row) -> dict:
    p = dict(row)
    p["finishes"] = json.loads(p["finishes"] or "[]")
    p["promo"] = bool(p["promo"])
    p["prices"] = {cur: cheapest_price(p, cur) for cur in CURRENCIES}
    return p


def cheapest_price(printing: dict, currency: str) -> float | None:
    """The lowest price of a printing over its finishes (nonfoil, foil, etched)."""
    values = [printing.get(f) for f in CURRENCIES[currency]]
    values = [v for v in values if v is not None]
    return min(values) if values else None


def available(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM printings LIMIT 1").fetchone() is not None


def status(conn: sqlite3.Connection) -> dict:
    return {
        "count": int(get_state(conn, "printings_count") or 0) if available(conn) else 0,
        "source_updated_at": get_state(conn, "printings_source_updated_at"),
        "imported_at": get_state(conn, "printings_imported_at"),
    }


_ORDER = "ORDER BY released_at DESC, set_code, length(collector_number), collector_number"


def for_card(conn: sqlite3.Connection, oracle_id: str) -> list[dict]:
    """Every printing of a card, newest first."""
    rows = conn.execute(f"SELECT * FROM printings WHERE oracle_id = ? {_ORDER}", (oracle_id,))
    return [_to_dict(r) for r in rows]


def for_cards(conn: sqlite3.Connection, oracle_ids: Iterable[str]) -> dict[str, list[dict]]:
    ids = list(dict.fromkeys(oracle_ids))
    out: dict[str, list[dict]] = {}
    for start in range(0, len(ids), 500):
        chunk = ids[start : start + 500]
        rows = conn.execute(
            f"SELECT * FROM printings WHERE oracle_id IN ({','.join('?' * len(chunk))}) {_ORDER}",
            chunk,
        )
        for r in rows:
            out.setdefault(r["oracle_id"], []).append(_to_dict(r))
    return out


def get(conn: sqlite3.Connection, printing_id: str) -> dict | None:
    row = conn.execute("SELECT * FROM printings WHERE id = ?", (printing_id,)).fetchone()
    return _to_dict(row) if row else None


def find(
    conn: sqlite3.Connection, oracle_id: str, set_code: str, collector_number: str | None = None
) -> str | None:
    """The id of a card's printing in a set ("2X2", optionally its collector number)."""
    sql = "SELECT id FROM printings WHERE oracle_id = ? AND set_code = ?"
    args: list = [oracle_id, set_code.upper()]
    if collector_number:
        row = conn.execute(sql + " AND collector_number = ?", [*args, collector_number])
        if found := row.fetchone():
            return found["id"]
    row = conn.execute(sql + f" {_ORDER} LIMIT 1", args).fetchone()
    return row["id"] if row else None


# Default basic lands -----------------------------------------------------------

# Kept in app_state as JSON {oracle_id: printing id}; used by every deck that has no printing of
# its own for that land.
BASICS_KEY = "default_basics"
COMMON_BASICS = ("Plains", "Island", "Swamp", "Mountain", "Forest")
OTHER_BASICS = ("Wastes", *(f"Snow-Covered {n}" for n in (*COMMON_BASICS, "Wastes")))


def basic_defaults(conn: sqlite3.Connection) -> dict[str, str]:
    return json.loads(get_state(conn, BASICS_KEY) or "{}")


def basics(conn: sqlite3.Connection) -> list[dict]:
    """The basic lands in the usual order, each with its default printing (or None)."""
    names = (*COMMON_BASICS, *OTHER_BASICS)
    rows = conn.execute(
        f"""SELECT oracle_id, name, image_normal FROM cards
            WHERE name IN ({",".join("?" * len(names))}) AND type_line LIKE 'Basic %'""",
        names,
    ).fetchall()
    chosen = basic_defaults(conn)
    out = []
    for r in sorted(rows, key=lambda r: names.index(r["name"])):
        p = get(conn, chosen[r["oracle_id"]]) if r["oracle_id"] in chosen else None
        out.append(
            {
                "oracle_id": r["oracle_id"],
                "name": r["name"],
                "common": r["name"] in COMMON_BASICS,
                "image_normal": (p or r)["image_normal"],
                "printing": p,
            }
        )
    return out


def set_basic_default(conn: sqlite3.Connection, oracle_id: str, printing_id: str | None) -> None:
    if oracle_id not in {b["oracle_id"] for b in basics(conn)}:
        raise ValueError("That is not a basic land")
    chosen = basic_defaults(conn)
    chosen.pop(oracle_id, None)
    if printing_id:
        p = get(conn, printing_id)
        if p is None or p["oracle_id"] != oracle_id:
            raise ValueError("That printing is not a printing of this land")
        chosen[oracle_id] = printing_id
    with conn:
        set_state(conn, BASICS_KEY, json.dumps(chosen) if chosen else None)
