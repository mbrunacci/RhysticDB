"""Routes for the Suggestions tab: card suggestions and comparison with competitive decks."""

from __future__ import annotations

import sqlite3
import threading

from fastapi import APIRouter, HTTPException, Query

from rhysticdb import db
from rhysticdb.analysis.model import CACHE
from rhysticdb.api.collections import Conn
from rhysticdb.decks import service
from rhysticdb.decks.formats import FORMATS
from rhysticdb.meta.importer import summary

router = APIRouter(prefix="/api")

SOURCES = {
    "topdeck": {"name": "TopDeck.gg", "url": "https://topdeck.gg"},
    "mtgodecklistcache": {
        "name": "MTGODecklistCache",
        "url": "https://github.com/Badaro/MTGODecklistCache",
    },
}


def _sources(conn: sqlite3.Connection, fmt: str) -> list[dict]:
    rows = conn.execute(
        "SELECT source, COUNT(*) AS events, MIN(start_date) AS first, MAX(start_date) AS last "
        "FROM meta_events WHERE format = ? GROUP BY source",
        (fmt,),
    ).fetchall()
    return [
        {**SOURCES.get(r["source"], {"name": r["source"], "url": None}), **dict(r)} for r in rows
    ]


def describe_decks(conn: sqlite3.Connection, neighbours: list[dict]) -> None:
    """Adds who played each similar list, where and when (its first copy), and its archetype,
    so the app can link to the tournament deck pages."""
    ids = [n["deck_ids"][0] for n in neighbours if n.get("deck_ids")]
    if not ids:
        return
    rows = conn.execute(
        f"""SELECT d.id, d.player_name, d.standing, e.name, e.start_date, a.id AS archetype_id,
                   a.label AS archetype
            FROM meta_decks d JOIN meta_events e ON e.id = d.event_id
            LEFT JOIN meta_deck_archetypes da ON da.deck_id = d.id
            LEFT JOIN meta_archetypes a ON a.id = da.archetype_id
            WHERE d.id IN ({",".join("?" * len(ids))})""",
        ids,
    ).fetchall()
    by_id = {r["id"]: dict(r) for r in rows}
    for n in neighbours:
        n["deck"] = by_id.get(n["deck_ids"][0]) if n.get("deck_ids") else None


@router.get("/meta/status")
def meta_status(conn: sqlite3.Connection = Conn) -> list[dict]:
    """Formats with imported tournament data."""
    return [{**r, "name": FORMATS.get(r["format"], r["format"])} for r in summary(conn)]


@router.get("/meta/{fmt}/archetypes")
def archetypes(fmt: str, conn: sqlite3.Connection = Conn) -> dict:
    """The format's archetypes (found by clustering decklists), most played first."""
    if fmt not in FORMATS:
        raise HTTPException(404, f"Unknown format {fmt!r}")
    model = CACHE.get(conn, fmt)
    if not model.archetypes:
        return {"format": fmt, "built_at": None, "archetypes": []}
    clustered = sum(a.decks for a in model.archetypes.archetypes)
    return {
        "format": fmt,
        "built_at": model.archetypes.built_at,
        "decks": len(model.decks),
        "other": round(1 - clustered / len(model.decks), 4) if model.decks else None,
        "archetypes": [
            {
                "id": a.id, "label": a.label, "colors": a.colors, "decks": a.decks,
                "share": a.share, "playstyle": a.playstyle,
                "win_rate": model.winrates.archetype(a.id) if model.winrates else None,
                "cards": [{"name": model.feats.name(s["oracle_id"]), "share": s["share"]}
                          for s in a.signature],
            }
            for a in model.archetypes.archetypes
        ],
    }  # fmt: skip


def _model_with_winrates(conn: sqlite3.Connection, fmt: str):
    if fmt not in FORMATS:
        raise HTTPException(404, f"Unknown format {fmt!r}")
    model = CACHE.get(conn, fmt)
    if not model.winrates or not model.winrates.records:
        raise HTTPException(404, f"No archetypes with match results for {fmt} yet")
    return model


@router.get("/meta/{fmt}/winrates")
def winrates(fmt: str, top: int = Query(12, ge=2, le=60), conn: sqlite3.Connection = Conn) -> dict:
    """Archetype win rates (Swiss rounds) and the matchup table of the `top` most played."""
    model = _model_with_winrates(conn, fmt)
    wr = model.winrates
    rows = [{"id": a, "label": model.label(a), **wr.archetype(a)} for a in wr.records]
    rows.sort(key=lambda r: -(r["expected"] or 0))
    common = sorted(wr.field, key=lambda a: -wr.field[a])[:top]
    return {
        "format": fmt,
        "matches": len(wr.matches),
        "archetypes": rows,
        "matchups": {
            "archetypes": [{"id": a, "label": model.label(a)} for a in common],
            "rows": [[wr.matchup(a, b) for b in common] for a in common],
        },
    }


@router.get("/meta/{fmt}/archetypes/{archetype_id}/cards")
def archetype_cards(fmt: str, archetype_id: int, conn: sqlite3.Connection = Conn) -> dict:
    """How the archetype's decks did with and without each card (month-adjusted)."""
    model = _model_with_winrates(conn, fmt)
    if archetype_id not in model.winrates.records:
        raise HTTPException(404, f"No archetype {archetype_id} with matches in {fmt}")
    cards = model.winrates.cards(archetype_id, model.decks)
    return {
        "format": fmt,
        "archetype": {"id": archetype_id, "label": model.label(archetype_id),
                      **model.winrates.archetype(archetype_id)},
        "cards": [{"name": model.feats.name(c["oracle_id"]), **c} for c in cards],
    }  # fmt: skip


@router.get("/collections/{collection_id}/suggestions")
def suggestions(
    collection_id: int,
    format: str | None = Query(None, description="defaults to the deck's format"),
    top: int = Query(20, ge=1, le=60),
    theme: float = Query(0.5, ge=0, le=1, description="0 = competitive fit, 1 = deck's theme"),
    conn: sqlite3.Connection = Conn,
) -> dict:
    try:
        coll = service.get(conn, collection_id)
    except service.NotFound as e:
        raise HTTPException(404, str(e)) from e
    fmt = format or coll["format"]
    available = [r["format"] for r in summary(conn) if r["lists"]]
    if not fmt or fmt not in available:
        return {"available": False, "format": fmt, "formats_with_data": available}
    deck = {
        r["oracle_id"]: r["quantity"]
        for r in conn.execute(
            "SELECT oracle_id, SUM(quantity) AS quantity FROM collection_cards "
            "WHERE collection_id = ? AND board = 'main' GROUP BY oracle_id",
            (collection_id,),
        )
    }
    if not deck:
        return {"available": True, "empty": True, "format": fmt, "formats_with_data": available}
    model = CACHE.get(conn, fmt)
    result = model.analyse(conn, deck, top=top, theme=theme)
    describe_decks(conn, result["comparison"]["neighbours"])
    return {
        "available": True,
        "empty": False,
        **result,
        "formats_with_data": available,
        "sources": _sources(conn, fmt),
    }


def warm_up(db_path) -> threading.Thread:
    """Build the models for formats with data in the background, so the first visit to the
    Suggestions tab is fast. Errors are ignored here: the request will rebuild and report."""

    def run():
        try:
            conn = db.connect(db_path)
            try:
                for r in summary(conn):
                    if r["lists"]:
                        CACHE.get(conn, r["format"])
            finally:
                conn.close()
        except Exception:  # noqa: BLE001
            pass

    thread = threading.Thread(target=run, name="rhysticdb-warm-up", daemon=True)
    thread.start()
    return thread
