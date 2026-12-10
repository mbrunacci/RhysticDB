"""Routes for the browsing pages: tournament decks, archetypes, cards and deck comparisons.

Tournament decks are never copied into the user's own tables to be shown: they are read
straight from the meta_* tables. "Copy to my decks" in the app uses the normal create
endpoint with the list as text.
"""

from __future__ import annotations

import sqlite3

import numpy as np
from fastapi import APIRouter, HTTPException, Query

from rhysticdb.analysis.compare import compare, side_numbers
from rhysticdb.analysis.features import CardFeatures
from rhysticdb.analysis.model import CACHE, FormatModel
from rhysticdb.api.analysis import _sources
from rhysticdb.api.collections import Conn
from rhysticdb.cards import repo as cards
from rhysticdb.decks.formats import FORMATS, legality
from rhysticdb.meta.importer import summary

router = APIRouter(prefix="/api")

CARD_FIELDS = (
    "oracle_id",
    "name",
    "mana_cost",
    "cmc",
    "type_line",
    "image_normal",
    "image_back",
    "colors",
)


def _cards(conn: sqlite3.Connection, oids) -> dict[str, dict]:
    found = cards.get_cards(conn, oids)
    return {o: {k: c.get(k) for k in CARD_FIELDS} for o, c in found.items()}


def _model(conn: sqlite3.Connection, fmt: str) -> FormatModel:
    if fmt not in FORMATS:
        raise HTTPException(404, f"Unknown format {fmt!r}")
    if not any(r["format"] == fmt and r["lists"] for r in summary(conn)):
        raise HTTPException(404, f"No tournament decklists for {fmt} yet")
    return CACHE.get(conn, fmt)


def _archetype(model: FormatModel, archetype_id: int):
    found = (
        next((a for a in model.archetypes.archetypes if a.id == archetype_id), None)
        if (model.archetypes)
        else None
    )
    if not found:
        raise HTTPException(404, f"No archetype {archetype_id} in {model.fmt}")
    return found


def _members(conn: sqlite3.Connection, archetype_id: int) -> list[int]:
    return [
        r[0]
        for r in conn.execute(
            "SELECT deck_id FROM meta_deck_archetypes WHERE archetype_id = ?", (archetype_id,)
        )
    ]


# Tournament decks --------------------------------------------------------------------------


@router.get("/meta/decks/{deck_id}")
def meta_deck(deck_id: int, conn: sqlite3.Connection = Conn) -> dict:
    """One tournament entry with its decklist, event, record and archetype."""
    row = conn.execute(
        """SELECT d.*, e.name AS event_name, e.format, e.start_date, e.players, e.source,
                  e.source_id
           FROM meta_decks d JOIN meta_events e ON e.id = d.event_id WHERE d.id = ?""",
        (deck_id,),
    ).fetchone()
    if not row or not row["has_list"]:
        raise HTTPException(404, f"No tournament decklist {deck_id}")
    lines = conn.execute(
        "SELECT oracle_id, board, quantity FROM meta_deck_cards WHERE deck_id = ?", (deck_id,)
    ).fetchall()
    info = _cards(conn, [r["oracle_id"] for r in lines])
    arch = conn.execute(
        """SELECT a.id, a.label, a.playstyle, da.similarity FROM meta_deck_archetypes da
           JOIN meta_archetypes a ON a.id = da.archetype_id WHERE da.deck_id = ?""",
        (deck_id,),
    ).fetchone()
    deck_cards = [
        {
            **info.get(r["oracle_id"], {"oracle_id": r["oracle_id"], "name": r["oracle_id"]}),
            "board": r["board"],
            "quantity": r["quantity"],
        }
        for r in lines
    ]
    deck_cards.sort(key=lambda c: (c["board"] != "main", c.get("cmc") or 0, c["name"]))
    return {
        "id": deck_id,
        "format": row["format"],
        "player": row["player_name"],
        "standing": row["standing"],
        "record": {"wins": row["wins"], "losses": row["losses"], "draws": row["draws"]},
        "event": {
            "name": row["event_name"],
            "date": row["start_date"],
            "players": row["players"],
            "source": row["source"],
        },
        "archetype": dict(arch) if arch else None,
        "cards": deck_cards,
        "counts": {
            b: sum(c["quantity"] for c in deck_cards if c["board"] == b) for b in ("main", "side")
        },
        "sources": [s for s in _sources(conn, row["format"]) if s["source"] == row["source"]],
    }


# Archetypes --------------------------------------------------------------------------------


@router.get("/meta/{fmt}/archetypes/{archetype_id}")
def archetype_page(fmt: str, archetype_id: int, conn: sqlite3.Connection = Conn) -> dict:
    """An archetype: its typical cards (with average copies), win rate, every matchup with
    enough games, and recent decklists."""
    model = _model(conn, fmt)
    a = _archetype(model, archetype_id)
    members = [d for d in _members(conn, archetype_id) if d in model.decks]
    info = _cards(conn, [s["oracle_id"] for s in a.signature])
    typical = []
    for s in a.signature:
        copies = [
            model.decks[d][s["oracle_id"]] for d in members if s["oracle_id"] in model.decks[d]
        ]
        typical.append(
            {
                **info.get(s["oracle_id"], {"oracle_id": s["oracle_id"]}),
                "share": s["share"],
                "overall": s["overall"],
                "copies": round(sum(copies) / len(copies), 1) if copies else None,
            }
        )
    matchups = []
    wr = model.winrates
    if wr and archetype_id in wr.strength:
        for b, field_share in sorted(wr.field.items(), key=lambda kv: -kv[1]):
            m = wr.matchup(archetype_id, b) if b != archetype_id else None
            if m and m["games"] >= 10:
                matchups.append(
                    {"id": b, "label": model.label(b), "field_share": round(field_share, 4), **m}
                )
    rows = conn.execute(
        f"""SELECT d.id, d.player_name, d.standing, d.wins, d.losses, d.draws, e.name, e.start_date,
                   e.players, da.similarity
            FROM meta_deck_archetypes da JOIN meta_decks d ON d.id = da.deck_id
            JOIN meta_events e ON e.id = d.event_id
            WHERE da.archetype_id = ? AND d.has_list = 1
            ORDER BY e.start_date DESC, COALESCE(d.standing, 9999) LIMIT {60}""",
        (archetype_id,),
    ).fetchall()
    return {
        "format": fmt,
        "id": a.id,
        "label": a.label,
        "colors": a.colors,
        "playstyle": a.playstyle,
        "decks": a.decks,
        "share": a.share,
        "win_rate": wr.archetype(archetype_id) if wr else None,
        "typical": typical,
        "matchups": matchups,
        "lists": [dict(r) for r in rows],
        "sources": _sources(conn, fmt),
    }


# Cards -------------------------------------------------------------------------------------


@router.get("/cards/{oracle_id}/meta")
def card_meta(
    oracle_id: str,
    format: str | None = Query(None, description="default: where the card is played most"),
    conn: sqlite3.Connection = Conn,
) -> dict:
    """How tournament decks use a card: formats, play rate, copies, archetypes, the cards it
    is played with most, and cards like it (by rules text, types and tags)."""
    card = cards.get_card(conn, oracle_id)
    if not card:
        raise HTTPException(404, f"No card {oracle_id}")
    with_data = {r["format"] for r in summary(conn) if r["lists"]}
    played = {
        r["format"]: r["decks"]
        for r in conn.execute(
            """SELECT e.format, COUNT(DISTINCT d.id) AS decks FROM meta_deck_cards c
               JOIN meta_decks d ON d.id = c.deck_id JOIN meta_events e ON e.id = d.event_id
               WHERE c.oracle_id = ? AND c.board = 'main' GROUP BY e.format""",
            (oracle_id,),
        )
        if r["format"] in with_data
    }
    formats = sorted(with_data, key=lambda f: (-played.get(f, 0), f))
    legal_here = [f for f in formats if legality(card, f) in ("legal", "restricted")]
    fmt = (
        format
        or next(iter(sorted(played, key=lambda f: -played[f])), None)
        or (legal_here[0] if legal_here else None)
    )
    out = {
        "oracle_id": oracle_id,
        "name": card["name"],
        "card": card,
        "formats": [
            {"format": f, "decks": played.get(f, 0), "legality": legality(card, f)} for f in formats
        ],
        "format": fmt,
    }
    if not fmt or fmt not in with_data:
        return out
    model = CACHE.get(conn, fmt)
    n = model.cooc.count.get(oracle_id, 0)
    playing = [d for d, deck in model.decks.items() if oracle_id in deck]
    copies = [model.decks[d][oracle_id] for d in playing]
    out |= {
        "decks": n,
        "total": len(model.decks),
        "share": round(n / len(model.decks), 4) if model.decks else 0,
        "copies": round(sum(copies) / len(copies), 2) if copies else None,
        "archetypes": _card_archetypes(conn, model, playing),
        "played_with": _played_with(model, oracle_id),
        "similar": _similar(model, oracle_id, card),
        "sources": _sources(conn, fmt),
    }
    return out


def _card_archetypes(conn, model: FormatModel, playing: list[int], top: int = 12) -> list[dict]:
    if not playing or not model.archetypes:
        return []
    ids = set(playing)
    counts: dict[int, int] = {}
    for deck_id, arch in conn.execute(
        """SELECT da.deck_id, da.archetype_id FROM meta_deck_archetypes da
           JOIN meta_archetypes a ON a.id = da.archetype_id WHERE a.format = ?""",
        (model.fmt,),
    ):
        if deck_id in ids:
            counts[arch] = counts.get(arch, 0) + 1
    by_id = {a.id: a for a in model.archetypes.archetypes}
    rows = [
        {
            "id": a,
            "label": model.label(a),
            "decks": c,
            "of_archetype": round(c / by_id[a].decks, 3) if a in by_id and by_id[a].decks else None,
            "of_card": round(c / len(playing), 3),
        }
        for a, c in counts.items()
    ]
    rows.sort(key=lambda r: -r["decks"])
    return rows[:top]


def _played_with(model: FormatModel, oid: str, top: int = 15, min_together: int = 20) -> list:
    pairs = []
    for other, nab in model.cooc.partners.get(oid, {}).items():
        if nab < min_together or model.feats.is_basic_land(other):
            continue
        v = model.cooc.npmi(oid, other)
        if v is not None and v > 0:
            pairs.append((v, other, nab))
    pairs.sort(reverse=True)
    return [
        {
            "oracle_id": o,
            "name": model.feats.name(o),
            "npmi": round(v, 2),
            "together": nab,
            "image_normal": (model.feats.info.get(o) or {}).get("image_normal"),
            "image_back": (model.feats.info.get(o) or {}).get("image_back"),
        }
        for v, o, nab in pairs[:top]
    ]


def _similar(model: FormatModel, oid: str, card: dict, top: int = 12) -> list[dict]:
    """Cards like this one: closest content vectors among the format's legal cards."""
    sp = model.space
    if sp is None:
        return []
    i = sp.index.get(oid)
    if i is None:
        return []
    row = sp.matrix[i].toarray().ravel()
    sim = sp.similarity(row)
    sim[i] = -1
    out = []
    for j in np.argsort(-sim)[: top * 2]:
        other = sp.ids[j]
        if sim[j] <= 0 or model.feats.is_land(other) != model.feats.is_land(oid):
            continue
        info = model.feats.info.get(other) or {}
        out.append(
            {
                "oracle_id": other,
                "name": info.get("name", other),
                "image_normal": info.get("image_normal"),
                "image_back": info.get("image_back"),
                "similarity": round(float(sim[j]), 2),
                "decks": model.cooc.count.get(other, 0),
                "shares": sp.shared(other, row),
            }
        )
        if len(out) == top:
            break
    return out


# Comparing decks ---------------------------------------------------------------------------


def _resolve(conn: sqlite3.Connection, ref: str) -> dict:
    """A side of a comparison from its reference: c:<collection id> (your deck, main board),
    m:<tournament deck id>, or a:<format>:<archetype id> (the average of its decklists)."""
    kind, _, rest = ref.partition(":")
    try:
        if kind == "c":
            row = conn.execute(
                "SELECT id, name, format FROM collections WHERE id = ?", (int(rest),)
            ).fetchone()
            if not row:
                raise HTTPException(404, f"No deck {rest}")
            deck = {
                r[0]: r[1]
                for r in conn.execute(
                    "SELECT oracle_id, SUM(quantity) FROM collection_cards "
                    "WHERE collection_id = ? AND board = 'main' GROUP BY oracle_id",
                    (row["id"],),
                )
            }
            return {
                "ref": ref,
                "kind": "deck",
                "name": row["name"],
                "format": row["format"],
                "link": f"#/c/{row['id']}",
                "decks": [deck],
            }
        if kind == "m":
            d = meta_deck(int(rest), conn)
            deck = {c["oracle_id"]: c["quantity"] for c in d["cards"] if c["board"] == "main"}
            who = d["player"] or "a player"
            return {
                "ref": ref,
                "kind": "tournament deck",
                "format": d["format"],
                "name": f"{who}, {d['event']['name']}",
                "link": f"#/meta/deck/{rest}",
                "decks": [deck],
                "source": d["event"]["source"],
            }
        if kind == "a":
            fmt, _, aid = rest.partition(":")
            model = _model(conn, fmt)
            a = _archetype(model, int(aid))
            members = [model.decks[d] for d in _members(conn, a.id) if d in model.decks]
            return {
                "ref": ref,
                "kind": "archetype average",
                "name": a.label,
                "format": fmt,
                "link": f"#/meta/{fmt}/a/{a.id}",
                "decks": members,
            }
    except ValueError as e:
        raise HTTPException(400, f"Bad reference {ref!r}") from e
    raise HTTPException(400, f"Bad reference {ref!r}: use c:<id>, m:<id> or a:<format>:<id>")


@router.get("/compare")
def compare_decks(a: str, b: str, conn: sqlite3.Connection = Conn) -> dict:
    """Two decks side by side, per 60 cards: lands, mana value, curve and tags."""
    sides = [_resolve(conn, a), _resolve(conn, b)]
    if not all(s["decks"] for s in sides):
        raise HTTPException(404, "One of the two has no cards")
    feats = CardFeatures(conn, {c for s in sides for d in s["decks"] for c in d})
    nums = [side_numbers(s["decks"], feats) for s in sides]
    meta_formats = {s["format"] for s in sides if s["kind"] != "deck" and s["format"]}
    sources = [src for f in sorted(meta_formats) for src in _sources(conn, f)]
    return {
        "sides": [
            {k: v for k, v in s.items() if k != "decks"} | {"lists": n["decks"]}
            for s, n in zip(sides, nums, strict=True)
        ],
        "rows": compare(nums[0], nums[1], feats),
        "sources": sources,
    }
