"""Client for the TopDeck.gg tournament API (https://topdeck.gg/api/docs).

* free API key from https://topdeck.gg/developers, sent in the Authorization header
* the search endpoint allows 5 requests per minute; we space calls 12.5 s apart
* a 429 tells us how long to wait (Retry-After / retryAfterSeconds); we wait and retry once
* TopDeck asks every project using the API to show a visible credit and link to TopDeck.gg
"""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone

import httpx

from rhysticdb import __version__

BASE_URL = "https://topdeck.gg/api"
GAME = "Magic: The Gathering"
SEARCH_INTERVAL = 12.5  # seconds: 5 searches per minute
MAX_WAIT = 3600.0

# TopDeck format names (case sensitive) for our format keys.
TOPDECK_FORMATS = {
    "standard": "Standard",
    "pioneer": "Pioneer",
    "modern": "Modern",
    "legacy": "Legacy",
    "vintage": "Vintage",
    "pauper": "Pauper",
    "premodern": "Premodern",
}

STANDING_COLUMNS = ["name", "id", "decklist", "wins", "losses", "draws", "winsSwiss", "lossesSwiss"]


class TopDeckError(Exception):
    pass


class TopDeckClient:
    def __init__(
        self,
        api_key: str,
        http: httpx.AsyncClient | None = None,
        search_interval: float = SEARCH_INTERVAL,
    ):
        if not api_key:
            raise TopDeckError("No TopDeck API key. Get one at https://topdeck.gg/developers")
        self._http = http or httpx.AsyncClient(
            base_url=BASE_URL, timeout=httpx.Timeout(30, read=120)
        )
        self._headers = {
            "Authorization": api_key,
            "User-Agent": f"RhysticDB/{__version__} (+https://github.com/mbrunacci/RhysticDB)",
            "Accept": "application/json",
        }
        self._interval = search_interval
        self._next_allowed = 0.0

    async def __aenter__(self) -> TopDeckClient:
        return self

    async def __aexit__(self, *exc) -> None:
        await self._http.aclose()

    async def _wait_turn(self) -> None:
        delay = self._next_allowed - time.monotonic()
        if delay > 0:
            await asyncio.sleep(delay)
        self._next_allowed = time.monotonic() + self._interval

    async def search(
        self,
        fmt: str,
        start: datetime,
        end: datetime,
        participant_min: int | None = None,
    ) -> list[dict]:
        """Completed tournaments of one format in [start, end), with standings, decklists
        and every round's results."""
        body = {
            "game": GAME,
            "format": TOPDECK_FORMATS.get(fmt, fmt),
            "start": int(start.replace(tzinfo=start.tzinfo or timezone.utc).timestamp()),
            "end": int(end.replace(tzinfo=end.tzinfo or timezone.utc).timestamp()),
            "columns": STANDING_COLUMNS,
            "rounds": True,
            "tables": ["table", "players", "winner", "status"],
            "players": ["name", "id", "decklist"],
        }
        if participant_min:
            body["participantMin"] = participant_min
        for attempt in range(2):
            await self._wait_turn()
            resp = await self._http.post("/v2/tournaments", json=body, headers=self._headers)
            if resp.status_code == 429 and attempt == 0:
                wait = _retry_after(resp)
                if wait > MAX_WAIT:
                    raise TopDeckError(f"TopDeck rate limit: retry in {wait:.0f}s (daily budget?)")
                self._next_allowed = time.monotonic() + wait
                continue
            if resp.status_code in (401, 403):
                raise TopDeckError("TopDeck refused the API key (check RHYSTICDB_TOPDECK_API_KEY)")
            if resp.status_code >= 400:
                raise TopDeckError(f"TopDeck error {resp.status_code}: {resp.text[:300]}")
            data = resp.json()
            if not isinstance(data, list):
                raise TopDeckError(f"Unexpected TopDeck response: {str(data)[:300]}")
            return data
        raise TopDeckError("TopDeck kept rate limiting us; try again later")


def _retry_after(resp: httpx.Response) -> float:
    for value in (resp.headers.get("Retry-After"), _json_field(resp, "retryAfterSeconds")):
        try:
            if value is not None:
                return max(1.0, float(value))
        except (TypeError, ValueError):
            pass
    return 60.0


def _json_field(resp: httpx.Response, key: str):
    try:
        return resp.json().get(key)
    except (ValueError, AttributeError):
        return None
