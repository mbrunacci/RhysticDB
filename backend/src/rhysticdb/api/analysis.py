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
                "share": a.share,
                "cards": [{"name": model.feats.name(s["oracle_id"]), "share": s["share"]}
                          for s in a.signature],
            }
            for a in model.archetypes.archetypes
        ],
    }  # fmt: skip


@router.get("/collections/{collection_id}/suggestions")
def suggestions(
    collection_id: int,
    format: str | None = Query(None, description="defaults to the deck's format"),
    top: int = Query(20, ge=1, le=60),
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
    result = model.analyse(conn, deck, top=top)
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
