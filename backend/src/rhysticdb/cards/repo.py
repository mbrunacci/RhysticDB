"""Local card database: import from Scryfall bulk data, look cards up by name or id."""

from __future__ import annotations

import difflib
import json
import re
import sqlite3
import unicodedata
from collections.abc import Iterable
from datetime import datetime, timezone
from typing import Any

from rhysticdb.db import get_state, set_state

# Not real cards you can put in a deck.
EXCLUDED_LAYOUTS = {
    "token",
    "double_faced_token",
    "emblem",
    "art_series",
    "vanguard",
    "scheme",
    "planar",
}

JSON_FIELDS = ("colors", "color_identity", "keywords", "legalities", "produced_mana")


def name_key(name: str) -> str:
    """Normalize a card name for matching: case, accents, apostrophes, '/' vs '//'.

    'Lim-Dûl the Necromancer' -> 'lim-dul the necromancer'
    'Æther Vial'              -> 'aether vial'
    'Fire/Ice'                -> 'fire // ice'
    """
    s = unicodedata.normalize("NFKD", name)
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = s.lower().replace("æ", "ae").replace("’", "'").replace("‘", "'")
    s = re.sub(r"\s*/{1,2}\s*", " // ", s)
    return re.sub(r"\s+", " ", s).strip()


def _first_face(card: dict, field: str) -> Any:
    faces = card.get("card_faces") or []
    return faces[0].get(field) if faces else None


def _card_row(card: dict) -> tuple:
    faces = card.get("card_faces") or []
    images = card.get("image_uris") or _first_face(card, "image_uris") or {}
    # Only cards printed on two sides have an image per face; split and adventure cards don't.
    back = (faces[1].get("image_uris") or {}).get("normal") if len(faces) > 1 else None
    oracle_text = card.get("oracle_text")
    if oracle_text is None and faces:
        oracle_text = "\n//\n".join(f.get("oracle_text", "") for f in faces)
    mana_cost = card.get("mana_cost")
    if not mana_cost and faces:
        mana_cost = " // ".join(f.get("mana_cost", "") for f in faces if f.get("mana_cost"))
    colors = card.get("colors")
    if not colors and faces:  # double-faced cards keep their colors on the faces
        colors = sorted({c for f in faces for c in f.get("colors", [])})
    return (
        card.get("oracle_id") or _first_face(card, "oracle_id"),
        card["name"],
        card.get("layout"),
        mana_cost or "",
        card.get("cmc"),
        card.get("type_line") or _first_face(card, "type_line") or "",
        oracle_text or "",
        json.dumps(colors or []),
        json.dumps(card.get("color_identity") or []),
        json.dumps(card.get("keywords") or []),
        json.dumps(card.get("legalities") or {}),
        images.get("normal"),
        images.get("small"),
        card.get("scryfall_uri"),
        card.get("artist"),
        card.get("set_name"),
        card.get("rarity"),
        json.dumps(card.get("produced_mana") or []),
        back,
    )


def import_cards(
    conn: sqlite3.Connection, records: Iterable[dict], source_updated_at: str | None = None
) -> int:
    """Upsert cards from an oracle_cards bulk file and rebuild the name index.

    Cards are never deleted, so decks keep working even if a card vanishes from a dump.
    """
    count = 0
    with conn:
        conn.execute("DELETE FROM card_names")
        for card in records:
            if card.get("layout") in EXCLUDED_LAYOUTS or card.get("object") not in (None, "card"):
                continue
            row = _card_row(card)
            oracle_id = row[0]
            if not oracle_id:
                continue
            conn.execute(
                "INSERT OR REPLACE INTO cards VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", row
            )
            names = [(card["name"], 0)]
            names += [(f["name"], 1) for f in card.get("card_faces") or [] if f.get("name")]
            for display, priority in names:
                conn.execute(
                    "INSERT OR IGNORE INTO card_names VALUES (?,?,?,?)",
                    (name_key(display), oracle_id, display, priority),
                )
            count += 1
        set_state(conn, "cards_source_updated_at", source_updated_at)
        set_state(conn, "cards_imported_at", datetime.now(timezone.utc).isoformat())
        set_state(conn, "cards_count", str(count))
    return count


def _row_to_card(row: sqlite3.Row) -> dict:
    card = dict(row)
    for field in JSON_FIELDS:
        card[field] = (
            json.loads(card[field]) if card[field] else ([] if field != "legalities" else {})
        )
    return card


def get_cards(conn: sqlite3.Connection, oracle_ids: Iterable[str]) -> dict[str, dict]:
    ids = list(dict.fromkeys(oracle_ids))
    out: dict[str, dict] = {}
    for i in range(0, len(ids), 500):  # SQLite caps the number of ? parameters
        chunk = ids[i : i + 500]
        q = f"SELECT * FROM cards WHERE oracle_id IN ({','.join('?' * len(chunk))})"
        for row in conn.execute(q, chunk):
            out[row["oracle_id"]] = _row_to_card(row)
    return out


def get_card(conn: sqlite3.Connection, oracle_id: str) -> dict | None:
    return get_cards(conn, [oracle_id]).get(oracle_id)


def find_by_name(conn: sqlite3.Connection, name: str) -> str | None:
    """oracle_id for a name (full name preferred over a face name), or None."""
    row = conn.execute(
        "SELECT oracle_id FROM card_names WHERE name_key = ? ORDER BY priority LIMIT 1",
        (name_key(name),),
    ).fetchone()
    return row["oracle_id"] if row else None


def suggest(conn: sqlite3.Connection, name: str, n: int = 3) -> list[str]:
    """Close matches for a name we could not resolve (typos)."""
    rows = conn.execute("SELECT name_key, display_name FROM card_names").fetchall()
    by_key = {r["name_key"]: r["display_name"] for r in rows}
    matches = difflib.get_close_matches(name_key(name), list(by_key), n=n, cutoff=0.75)
    return [by_key[m] for m in matches]


# Typed names are matched with punctuation and spaces removed, so "basris lieut",
# "lightningbolt" and "fire ice" find Basri's Lieutenant, Lightning Bolt and Fire // Ice.
_IGNORED_IN_SEARCH = " '-,.:!?\"/&()"


def _squash_sql(column: str) -> str:
    """SQL expression for `column` with the ignored characters removed."""
    expr = column
    for ch in _IGNORED_IN_SEARCH:
        quoted = ch.replace("'", "''")  # SQL writes a quote inside a string as ''
        expr = f"REPLACE({expr}, '{quoted}', '')"
    return expr


def squash(text: str) -> str:
    """A name key without punctuation and spaces: "Basri's Lieutenant" -> "basrislieutenant"."""
    return "".join(c for c in name_key(text) if c not in _IGNORED_IN_SEARCH)


def autocomplete(conn: sqlite3.Connection, q: str, limit: int = 10) -> list[dict]:
    key = squash(q)
    if len(key) < 2:
        return []
    squashed = _squash_sql("cn.name_key")
    rows = conn.execute(
        f"""SELECT cn.oracle_id, c.name, MIN(instr({squashed}, ?)) AS pos
           FROM card_names cn JOIN cards c ON c.oracle_id = cn.oracle_id
           WHERE instr({squashed}, ?) > 0
           GROUP BY cn.oracle_id
           ORDER BY pos > 1, length(c.name), c.name
           LIMIT ?""",
        (key, key, limit),
    ).fetchall()
    return [{"oracle_id": r["oracle_id"], "name": r["name"]} for r in rows]


def status(conn: sqlite3.Connection) -> dict:
    count = conn.execute("SELECT COUNT(*) FROM cards").fetchone()[0]
    return {
        "count": count,
        "source_updated_at": get_state(conn, "cards_source_updated_at"),
        "imported_at": get_state(conn, "cards_imported_at"),
    }
