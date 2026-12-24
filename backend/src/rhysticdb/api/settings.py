"""Routes for the Settings page: choices that apply to every deck."""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from rhysticdb.api.collections import Conn
from rhysticdb.cards import printings

router = APIRouter(prefix="/api/settings")


class DefaultPrinting(BaseModel):
    printing_id: str | None = Field(None, max_length=60)  # null = no default


@router.get("/basics")
def basics(conn: sqlite3.Connection = Conn) -> dict:
    """The basic lands and the default printing chosen for each."""
    return {"available": printings.available(conn), "basics": printings.basics(conn)}


@router.put("/basics/{oracle_id}")
def set_basic(oracle_id: str, body: DefaultPrinting, conn: sqlite3.Connection = Conn) -> dict:
    try:
        printings.set_basic_default(conn, oracle_id, body.printing_id)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return basics(conn)
