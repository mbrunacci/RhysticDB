"""Routes for the Downloads page."""

from __future__ import annotations

import sqlite3
import time
from typing import Literal

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from rhysticdb.api.collections import Conn
from rhysticdb.downloads import catalog
from rhysticdb.scryfall import ScryfallError
from rhysticdb.scryfall.bulk import remote_size

router = APIRouter(prefix="/api/downloads")

CHECK_EVERY = 3600  # seconds: Scryfall makes new files about once a day


class JobRequest(BaseModel):
    action: Literal["scryfall", "archive", "recent", "archetypes", "update"]
    item: str | None = Field(None, max_length=40)  # for "scryfall", e.g. "oracle_cards"
    format: str | None = Field(None, max_length=20)
    days: int = Field(90, ge=1, le=730)  # for "recent"
    older: bool = False  # for "archive": MTGO results from 2020 on as well


@router.get("")
def status(conn: sqlite3.Connection = Conn) -> dict:
    """What we have. Works offline."""
    return catalog.status(conn)


@router.get("/storage")
def storage(request: Request) -> dict:
    return catalog.storage(request.app.state.db_path)


@router.get("/updates")
async def updates(request: Request, refresh: bool = False) -> dict:
    """The newest file Scryfall offers for each download (asked at most once an hour, unless
    the user presses the button)."""
    state = request.app.state
    cached = getattr(state, "bulk_index", None)
    if cached is None or time.monotonic() - cached[0] > (60 if refresh else CHECK_EVERY):
        try:
            index = await state.scryfall.bulk_data_index()
        except (ScryfallError, httpx.HTTPError) as e:
            raise HTTPException(502, f"Could not ask Scryfall for updates: {e}") from e
        found = {
            i["type"]: {"updated_at": i.get("updated_at"), "bytes": remote_size(i)}
            for i in index
            if i.get("type") in catalog.SCRYFALL
        }
        cached = state.bulk_index = (time.monotonic(), found)
    return cached[1]


@router.get("/jobs")
def jobs(request: Request) -> list[dict]:
    return request.app.state.jobs.list()


@router.post("/jobs", status_code=202)
def start(body: JobRequest, request: Request, conn: sqlite3.Connection = Conn) -> dict:
    manager = request.app.state.jobs
    if body.action == "scryfall" and not body.item:
        raise HTTPException(400, "Say which download (item)")
    if body.action in ("archive", "recent", "archetypes") and not body.format:
        raise HTTPException(400, "Say which format")
    try:
        if body.action == "scryfall":
            ids = [catalog.add_scryfall(conn, manager, body.item)]
        elif body.action == "archive":
            ids = [catalog.add_archive(conn, manager, body.format, body.older)]
        elif body.action == "recent":
            ids = [catalog.add_recent(conn, manager, body.format, body.days)]
        elif body.action == "archetypes":
            ids = [catalog.add_archetypes(conn, manager, body.format)]
        else:
            ids = catalog.add_updates(conn, manager, body.days)
    except catalog.NotPossible as e:
        raise HTTPException(409, str(e)) from e
    return {"ids": ids}


@router.delete("/jobs/{job_id}", status_code=204)
def cancel(job_id: int, request: Request) -> None:
    if not request.app.state.jobs.cancel(job_id):
        raise HTTPException(404, "That download is not running")
