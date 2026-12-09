"""Tables for tournament data. Kept apart from the deck builder's own tables (collections),
and created on demand, so this module can be added without touching db.py.

  meta_events      one tournament
  meta_decks       one player's entry in a tournament (record, standing, archetype)
  meta_deck_cards  the cards of that entry, resolved to oracle ids
  meta_matches     one match between two entries (for win rates later)
"""

from __future__ import annotations

import sqlite3

META_SCHEMA = """
CREATE TABLE IF NOT EXISTS meta_events (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    source       TEXT NOT NULL,          -- 'topdeck'
    source_id    TEXT NOT NULL,          -- the source's tournament id (TopDeck: TID)
    name         TEXT,
    format       TEXT NOT NULL,          -- our format key, e.g. 'modern'
    start_date   TEXT,                   -- ISO date
    players      INTEGER,
    swiss_rounds INTEGER,
    top_cut      INTEGER,
    imported_at  TEXT NOT NULL,
    UNIQUE (source, source_id)
);

CREATE TABLE IF NOT EXISTS meta_decks (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id    INTEGER NOT NULL REFERENCES meta_events(id) ON DELETE CASCADE,
    player_id   TEXT,
    player_name TEXT,
    archetype   TEXT,                    -- as labelled by the source, may be null
    standing    INTEGER,                 -- 1 = winner
    wins        INTEGER,                 -- Swiss record when the source gives it
    losses      INTEGER,
    draws       INTEGER,
    has_list    INTEGER NOT NULL DEFAULT 0,  -- 1 if we got a decklist
    unresolved  TEXT                     -- JSON list of card names we could not match
);
CREATE INDEX IF NOT EXISTS idx_meta_decks_event ON meta_decks(event_id);

CREATE TABLE IF NOT EXISTS meta_deck_cards (
    deck_id   INTEGER NOT NULL REFERENCES meta_decks(id) ON DELETE CASCADE,
    oracle_id TEXT NOT NULL,
    board     TEXT NOT NULL CHECK (board IN ('main', 'side')),
    quantity  INTEGER NOT NULL CHECK (quantity > 0),
    PRIMARY KEY (deck_id, oracle_id, board)
);
CREATE INDEX IF NOT EXISTS idx_meta_deck_cards_card ON meta_deck_cards(oracle_id);

CREATE TABLE IF NOT EXISTS meta_matches (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id   INTEGER NOT NULL REFERENCES meta_events(id) ON DELETE CASCADE,
    round      TEXT NOT NULL,
    is_playoff INTEGER NOT NULL DEFAULT 0,   -- top cut rounds, kept apart from Swiss
    deck_a     INTEGER REFERENCES meta_decks(id) ON DELETE CASCADE,
    deck_b     INTEGER REFERENCES meta_decks(id) ON DELETE CASCADE,
    result     TEXT NOT NULL CHECK (result IN ('a', 'b', 'draw')),
    games_a    INTEGER,
    games_b    INTEGER
);
CREATE INDEX IF NOT EXISTS idx_meta_matches_event ON meta_matches(event_id);

-- Archetypes found by clustering a format's decklists (analysis/archetypes.py).
-- Rebuilt as a whole per format, so ids change on every rebuild.
CREATE TABLE IF NOT EXISTS meta_archetype_models (
    format    TEXT PRIMARY KEY,
    built_at  TEXT NOT NULL,
    decks     INTEGER NOT NULL,          -- decklists clustered
    params    TEXT NOT NULL,             -- JSON: clustering settings
    idf       TEXT NOT NULL,             -- JSON {oracle_id: idf}, to place new decks
    style_scale TEXT                     -- JSON {feature: [mean, sd]} for playstyles
);

CREATE TABLE IF NOT EXISTS meta_archetypes (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    format         TEXT NOT NULL REFERENCES meta_archetype_models(format) ON DELETE CASCADE,
    label          TEXT NOT NULL,        -- e.g. "Izzet Arclight Phoenix Combo"
    colors         TEXT NOT NULL,        -- e.g. "UR", "" for colourless
    decks          INTEGER NOT NULL,
    share          REAL NOT NULL,        -- of the format's clustered decklists
    min_similarity REAL NOT NULL,        -- low percentile of its members' similarity
    signature      TEXT NOT NULL,        -- JSON [{oracle_id, share, overall}], most typical first
    centroid       TEXT NOT NULL,        -- JSON {oracle_id: weight}, unit length
    playstyle      TEXT NOT NULL DEFAULT ''  -- Aggro, Midrange, Control, Ramp or Combo
);
CREATE INDEX IF NOT EXISTS idx_meta_archetypes_format ON meta_archetypes(format);

CREATE TABLE IF NOT EXISTS meta_deck_archetypes (
    deck_id      INTEGER PRIMARY KEY REFERENCES meta_decks(id) ON DELETE CASCADE,
    archetype_id INTEGER NOT NULL REFERENCES meta_archetypes(id) ON DELETE CASCADE,
    similarity   REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_meta_deck_archetypes ON meta_deck_archetypes(archetype_id);
"""


# Columns added after the first release: (table, column, definition). CREATE TABLE IF NOT
# EXISTS leaves existing tables alone, so older databases get them here.
ADDED_COLUMNS = [
    ("meta_archetypes", "playstyle", "TEXT NOT NULL DEFAULT ''"),
    ("meta_archetype_models", "style_scale", "TEXT"),  # JSON {feature: [mean, sd]}
]


def init_meta(conn: sqlite3.Connection) -> None:
    conn.executescript(META_SCHEMA)
    for table, column, definition in ADDED_COLUMNS:
        have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        if column not in have:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
    conn.commit()
