"""Routes for decks and cubes, the active (under construction) deck, and local cards."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from rhysticdb import db
from rhysticdb.cards import repo as cards
from rhysticdb.decks import service
from rhysticdb.decks.formats import FORMATS

router = APIRouter(prefix="/api")

Kind = Literal["deck", "cube"]
Board = Literal["main", "side", "maybe"]


def get_conn(request: Request) -> Iterator[sqlite3.Connection]:
    conn = db.connect(request.app.state.db_path)
    try:
        yield conn
    finally:
        conn.close()


Conn = Depends(get_conn)


def _http(e: Exception) -> HTTPException:
    if isinstance(e, service.NotFound):
        return HTTPException(404, str(e))
    if isinstance(e, service.CardNotAllowed):
        return HTTPException(409, str(e))
    return HTTPException(400, str(e))


ERRORS = (service.NotFound, service.InvalidRequest, service.CardNotAllowed)


# Models ----------------------------------------------------------------------


class CollectionCreate(BaseModel):
    kind: Kind
    name: str = Field(min_length=1, max_length=200)
    format: str | None = None
    description: str = ""
    under_construction: bool = False
    list: str | None = Field(None, description="Optional pasted card list to start with")


class CollectionUpdate(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=200)
    format: str | None = None
    description: str | None = None
    under_construction: bool | None = None


class CardAdd(BaseModel):
    oracle_id: str | None = None
    name: str | None = None
    board: Board = "main"
    quantity: int = Field(1, ge=1, le=100)


class CardChange(BaseModel):
    quantity: int | None = Field(None, ge=0, le=100)
    new_board: Board | None = None


class ImportRequest(BaseModel):
    text: str
    replace: bool = False


class ActiveRequest(BaseModel):
    collection_id: int | None


# Meta ------------------------------------------------------------------------


@router.get("/formats")
def formats() -> list[dict]:
    return [{"key": k, "name": v} for k, v in FORMATS.items()]


@router.get("/carddb/status")
def carddb_status(conn: sqlite3.Connection = Conn) -> dict:
    return cards.status(conn)


@router.get("/cards/local/autocomplete")
def local_autocomplete(
    q: str = Query(..., min_length=2), conn: sqlite3.Connection = Conn
) -> list[dict]:
    return cards.autocomplete(conn, q)


# Collections -----------------------------------------------------------------


@router.get("/collections")
def list_collections(kind: Kind | None = None, conn: sqlite3.Connection = Conn) -> list[dict]:
    return service.list_collections(conn, kind)


@router.post("/collections", status_code=201)
def create_collection(body: CollectionCreate, conn: sqlite3.Connection = Conn) -> dict:
    try:
        created = service.create(
            conn, body.kind, body.name, body.format, body.description, body.under_construction
        )
        report = None
        if body.list and body.list.strip():
            report = service.import_text(conn, created["id"], body.list).as_dict()
        return {**service.detail(conn, created["id"]), "import_report": report}
    except ERRORS as e:
        raise _http(e) from e


@router.get("/collections/{collection_id}")
def get_collection(collection_id: int, conn: sqlite3.Connection = Conn) -> dict:
    try:
        return service.detail(conn, collection_id)
    except ERRORS as e:
        raise _http(e) from e


@router.patch("/collections/{collection_id}")
def update_collection(
    collection_id: int, body: CollectionUpdate, conn: sqlite3.Connection = Conn
) -> dict:
    changes = body.model_dump(exclude_unset=True)
    try:
        service.update(conn, collection_id, **changes)
        return service.detail(conn, collection_id)
    except ERRORS as e:
        raise _http(e) from e


@router.delete("/collections/{collection_id}", status_code=204)
def delete_collection(collection_id: int, conn: sqlite3.Connection = Conn) -> Response:
    try:
        service.delete(conn, collection_id)
    except ERRORS as e:
        raise _http(e) from e
    return Response(status_code=204)


@router.post("/collections/{collection_id}/cards")
def add_card(collection_id: int, body: CardAdd, conn: sqlite3.Connection = Conn) -> dict:
    try:
        added = service.add_card(
            conn, collection_id, body.oracle_id, body.name, body.board, body.quantity
        )
        return {"added": added, "collection": service.detail(conn, collection_id)}
    except ERRORS as e:
        raise _http(e) from e


@router.patch("/collections/{collection_id}/cards/{board}/{oracle_id}")
def change_card(
    collection_id: int,
    board: Board,
    oracle_id: str,
    body: CardChange,
    conn: sqlite3.Connection = Conn,
) -> dict:
    try:
        service.set_card(conn, collection_id, oracle_id, board, body.quantity, body.new_board)
        return service.detail(conn, collection_id)
    except ERRORS as e:
        raise _http(e) from e


@router.delete("/collections/{collection_id}/cards/{board}/{oracle_id}")
def remove_card(
    collection_id: int, board: Board, oracle_id: str, conn: sqlite3.Connection = Conn
) -> dict:
    try:
        service.remove_card(conn, collection_id, oracle_id, board)
        return service.detail(conn, collection_id)
    except ERRORS as e:
        raise _http(e) from e


@router.post("/collections/{collection_id}/import")
def import_list(collection_id: int, body: ImportRequest, conn: sqlite3.Connection = Conn) -> dict:
    try:
        report = service.import_text(conn, collection_id, body.text, body.replace)
        return {"report": report.as_dict(), "collection": service.detail(conn, collection_id)}
    except ERRORS as e:
        raise _http(e) from e


@router.get("/collections/{collection_id}/export")
def export_list(collection_id: int, conn: sqlite3.Connection = Conn) -> Response:
    try:
        text = service.export_text(conn, collection_id)
    except ERRORS as e:
        raise _http(e) from e
    return Response(text, media_type="text/plain; charset=utf-8")


# Active (under construction) collection --------------------------------------


@router.get("/active")
def get_active(conn: sqlite3.Connection = Conn) -> dict | None:
    active_id = service.get_active_id(conn)
    if active_id is None:
        return None
    try:
        return service.detail(conn, active_id)
    except service.NotFound:
        service.set_active(conn, None)
        return None


@router.put("/active")
def set_active(body: ActiveRequest, conn: sqlite3.Connection = Conn) -> dict | None:
    try:
        service.set_active(conn, body.collection_id)
    except ERRORS as e:
        raise _http(e) from e
    return get_active(conn)
