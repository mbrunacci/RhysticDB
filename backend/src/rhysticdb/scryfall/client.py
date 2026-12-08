"""A small, polite async client for the Scryfall API.

Implements the rules from https://scryfall.com/docs/api and /docs/api/rate-limits:
  * explicit User-Agent and Accept headers on every request
  * 2 req/s for /cards/search, /cards/named, /cards/random, /cards/collection
  * 10 req/s for everything else
  * never ignore HTTP 429: back off for 30 seconds
  * cache responses (default 24h)

For anything heavy (lots of lookups, full card pool analysis) use the bulk data
files instead of hammering the API. See docs/PLAN.md.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx

from rhysticdb.config import settings

SLOW_ENDPOINTS = ("/cards/search", "/cards/named", "/cards/random", "/cards/collection")
SLOW_INTERVAL = 0.5  # seconds between requests (2/s)
FAST_INTERVAL = 0.1  # seconds between requests (10/s)
BACKOFF_ON_429 = 30.0


class ScryfallError(Exception):
    def __init__(self, status: int, details: str):
        super().__init__(f"Scryfall error {status}: {details}")
        self.status = status
        self.details = details


class _Throttle:
    """Enforces a minimum interval between calls, shared across tasks."""

    def __init__(self, interval: float):
        self.interval = interval
        self._lock = asyncio.Lock()
        self._next_allowed = 0.0

    async def wait(self) -> None:
        async with self._lock:
            now = time.monotonic()
            if now < self._next_allowed:
                await asyncio.sleep(self._next_allowed - now)
            self._next_allowed = time.monotonic() + self.interval

    def block_for(self, seconds: float) -> None:
        self._next_allowed = max(self._next_allowed, time.monotonic() + seconds)


class ScryfallClient:
    def __init__(self, http: httpx.AsyncClient | None = None):
        self._http = http or httpx.AsyncClient(
            base_url=settings.scryfall_base_url,
            headers={"User-Agent": settings.user_agent, "Accept": "application/json"},
            timeout=15.0,
        )
        self._slow = _Throttle(SLOW_INTERVAL)
        self._fast = _Throttle(FAST_INTERVAL)
        self._cache: dict[tuple[str, tuple], tuple[float, Any]] = {}

    async def aclose(self) -> None:
        await self._http.aclose()

    async def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        params = {k: v for k, v in (params or {}).items() if v is not None}
        key = (path, tuple(sorted(params.items())))
        cached = self._cache.get(key)
        # /cards/random is never cached, otherwise it would not be random.
        if (
            cached
            and path != "/cards/random"
            and time.monotonic() - cached[0] < settings.cache_ttl_seconds
        ):
            return cached[1]

        throttle = self._slow if path.startswith(SLOW_ENDPOINTS) else self._fast
        await throttle.wait()
        resp = await self._http.get(path, params=params)

        if resp.status_code == 429:
            self._slow.block_for(BACKOFF_ON_429)
            self._fast.block_for(BACKOFF_ON_429)
            raise ScryfallError(429, "Rate limited by Scryfall, backing off for 30s")
        if resp.status_code >= 400:
            try:
                details = resp.json().get("details", resp.text)
            except ValueError:
                details = resp.text
            raise ScryfallError(resp.status_code, details)

        data = resp.json()
        self._cache[key] = (time.monotonic(), data)
        return data

    # Convenience wrappers -------------------------------------------------

    async def named(self, name: str, fuzzy: bool = True) -> dict:
        return await self.get("/cards/named", {"fuzzy" if fuzzy else "exact": name})

    async def random(self, q: str | None = None) -> dict:
        return await self.get("/cards/random", {"q": q})

    async def search(self, q: str, page: int = 1) -> dict:
        return await self.get("/cards/search", {"q": q, "page": page})

    async def autocomplete(self, q: str) -> dict:
        return await self.get("/cards/autocomplete", {"q": q})
