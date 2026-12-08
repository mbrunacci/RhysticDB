"""SQLite storage. One file (data/rhysticdb.sqlite by default), no server needed.

Tables:
  cards             local copy of Scryfall oracle_cards (one row per unique card)
  card_names        lookup keys for names, including each face of double-faced cards
  collections       decks and cubes
  collection_cards  which cards (and how many) are in each collection, per board
  app_state         small key/value settings (active deck, card import info)
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS cards (
    oracle_id      TEXT PRIMARY KEY,
    name           TEXT NOT NULL,
    layout         TEXT,
    mana_cost      TEXT,
    cmc            REAL,
    type_line      TEXT,
    oracle_text    TEXT,
    colors         TEXT,   -- JSON list
    color_identity TEXT,   -- JSON list
    keywords       TEXT,   -- JSON list
    legalities     TEXT,   -- JSON object
    image_normal   TEXT,
    image_small    TEXT,
    scryfall_uri   TEXT,
    artist         TEXT,
    set_name       TEXT,
    rarity         TEXT
);

CREATE TABLE IF NOT EXISTS card_names (
    name_key     TEXT NOT NULL,     -- normalized, see cards.names.name_key
    oracle_id    TEXT NOT NULL,
    display_name TEXT NOT NULL,
    priority     INTEGER NOT NULL,  -- 0 = full card name, 1 = name of one face
    PRIMARY KEY (name_key, oracle_id)
);
CREATE INDEX IF NOT EXISTS idx_card_names_key ON card_names(name_key);

CREATE TABLE IF NOT EXISTS collections (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    kind               TEXT NOT NULL CHECK (kind IN ('deck', 'cube')),
    name               TEXT NOT NULL,
    format             TEXT,
    description        TEXT NOT NULL DEFAULT '',
    under_construction INTEGER NOT NULL DEFAULT 0,
    created_at         TEXT NOT NULL,
    updated_at         TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS collection_cards (
    collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
    oracle_id     TEXT NOT NULL,
    board         TEXT NOT NULL CHECK (board IN ('main', 'side', 'maybe')),
    quantity      INTEGER NOT NULL CHECK (quantity > 0),
    PRIMARY KEY (collection_id, oracle_id, board)
);

CREATE TABLE IF NOT EXISTS app_state (
    key   TEXT PRIMARY KEY,
    value TEXT
);
"""


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    # check_same_thread=False: FastAPI may open the connection and use it on different
    # worker threads within one request. Each request gets its own connection.
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    conn.commit()


def get_state(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM app_state WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_state(conn: sqlite3.Connection, key: str, value: str | None) -> None:
    if value is None:
        conn.execute("DELETE FROM app_state WHERE key = ?", (key,))
    else:
        conn.execute(
            "INSERT INTO app_state (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
