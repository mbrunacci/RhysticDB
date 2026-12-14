"""SQLite storage. One file (data/rhysticdb.sqlite by default), no server needed.

Tables:
  cards             local copy of Scryfall oracle_cards (one row per unique card)
  card_names        lookup keys for names, including each face of double-faced cards
  collections       decks and cubes
  collection_cards  which cards (and how many) are in each collection, per board, and the
                    custom tag you gave the card in that deck (for grouping)
  app_state         small key/value settings (active deck, card import info)
  tags              Scryfall Tagger oracle tags (gameplay tags like "spot removal")
  card_tags         which card has which tag
  tag_closure       every tag with each of its ancestors (for rolling up into parent tags)
  tag_prefs         tags you chose to hide or show
"""

from __future__ import annotations

import sqlite3
from pathlib import Path

SCHEMA_VERSION = 6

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
    rarity         TEXT,
    produced_mana  TEXT,   -- JSON list of colours the card can make (W U B R G C), lands mostly
    image_back     TEXT    -- back face image of two-sided cards (transform, modal_dfc)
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
    tag           TEXT,
    PRIMARY KEY (collection_id, oracle_id, board)
);

CREATE TABLE IF NOT EXISTS tags (
    id          TEXT PRIMARY KEY,
    label       TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    uri         TEXT,
    parent_ids  TEXT NOT NULL DEFAULT '[]',  -- JSON list
    hidden      INTEGER NOT NULL DEFAULT 0   -- effective visibility, see cards/tags.py
);

CREATE TABLE IF NOT EXISTS card_tags (
    oracle_id TEXT NOT NULL,
    tag_id    TEXT NOT NULL,
    weight     TEXT,   -- very_strong, strong, median or weak
    annotation TEXT,   -- optional note on this tagging
    PRIMARY KEY (oracle_id, tag_id)
);

-- Your own choices to hide or show a tag. Keyed by the stable tag id, so they survive
-- the daily tag re-imports (labels and slugs can change, ids don't).
CREATE TABLE IF NOT EXISTS tag_prefs (
    tag_id TEXT PRIMARY KEY,
    hidden INTEGER NOT NULL  -- 1 = always hide, 0 = always show
);

CREATE TABLE IF NOT EXISTS tag_closure (
    tag_id      TEXT NOT NULL,
    ancestor_id TEXT NOT NULL,
    depth       INTEGER NOT NULL,  -- 0 = the tag itself, 1 = parent, 2 = grandparent...
    PRIMARY KEY (tag_id, ancestor_id)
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


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}


def init_db(conn: sqlite3.Connection) -> None:
    """Create missing tables and upgrade databases made by older versions in place."""
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    conn.executescript(SCHEMA)
    if 0 < version < 3:
        # v3: tag visibility by stable id instead of label patterns, tagging annotations.
        if "hidden" not in _columns(conn, "tags"):
            conn.execute("ALTER TABLE tags ADD COLUMN hidden INTEGER NOT NULL DEFAULT 0")
        if "annotation" not in _columns(conn, "card_tags"):
            conn.execute("ALTER TABLE card_tags ADD COLUMN annotation TEXT")
        from rhysticdb.cards.tags import recompute_hidden  # avoid an import cycle

        recompute_hidden(conn)
    if 0 < version < 4 and "produced_mana" not in _columns(conn, "cards"):
        # v4: which colours a card produces (filled by the next `cards import`)
        conn.execute("ALTER TABLE cards ADD COLUMN produced_mana TEXT")
    if 0 < version < 5 and "image_back" not in _columns(conn, "cards"):
        # v5: back face images for the flip button (filled by the next `cards import`)
        conn.execute("ALTER TABLE cards ADD COLUMN image_back TEXT")
    if 0 < version < 6 and "tag" not in _columns(conn, "collection_cards"):
        # v6: a custom tag per card in a deck, to group the deck by
        conn.execute("ALTER TABLE collection_cards ADD COLUMN tag TEXT")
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
