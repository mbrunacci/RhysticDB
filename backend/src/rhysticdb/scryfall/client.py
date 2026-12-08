"""A small, polite async client for the Scryfall API.

  * explicit User-Agent and Accept headers on every request
  * per-endpoint rate limits and a 429 cooldown (see ratelimit.py)
  * responses cached in memory (24h by default)

Two ways to react to rate limiting:
  * wait_on_rate_limit=False (web server default): while a cooldown is active,
    fail immediately with ScryfallRateLimited and do not contact Scryfall at all.
  * wait_on_rate_limit=True (scripts): sleep through the cooldown, then retry once.

For anything heavy (whole card pool, many lookups) use bulk data instead:
see rhysticdb.scryfall.bulk.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx

from rhysticdb.config import settings
from rhysticdb.scryfall.ratelimit import RateLimiter, TTLCache

UNCACHED_PATHS = ("/cards/random",)  # caching these would defeat their purpose


class ScryfallError(Exception):
    def __init__(self, status: int, details: str):
        super().__init__(f"Scryfall error {status}: {details}")
        self.status = status
        self.details = details


class ScryfallRateLimited(ScryfallError):
    def __init__(self, retry_after: float):
        super().__init__(429, f"Rate limited by Scryfall, retry in {retry_after:.0f}s")
        self.retry_after = retry_after


def default_headers(accept: str = "application/json") -> dict[str, str]:
    return {"User-Agent": settings.user_agent, "Accept": accept}


class ScryfallClient:
    def __init__(
        self,
        http: httpx.AsyncClient | None = None,
        limiter: RateLimiter | None = None,
        cache: TTLCache | None = None,
        wait_on_rate_limit: bool = False,
    ):
        self._http = http or httpx.AsyncClient(
            base_url=settings.scryfall_base_url,
            headers=default_headers(),
            timeout=httpx.Timeout(15.0, read=60.0),
            follow_redirects=True,
        )
        self.limiter = limiter or RateLimiter()
        self.cache = cache or TTLCache(ttl=settings.cache_ttl_seconds)
        self.wait_on_rate_limit = wait_on_rate_limit

    async def __aenter__(self) -> ScryfallClient:
        return self

    async def __aexit__(self, *exc) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._http.aclose()

    async def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        params = {k: v for k, v in (params or {}).items() if v is not None}
        key = (path, tuple(sorted(params.items())))
        cacheable = not path.startswith(UNCACHED_PATHS)
        if cacheable and (hit := self.cache.get(key)) is not None:
            return hit

        attempts = 2 if self.wait_on_rate_limit else 1
        for attempt in range(attempts):
            if not self.wait_on_rate_limit and self.limiter.cooldown_remaining > 0:
                raise ScryfallRateLimited(self.limiter.cooldown_remaining)
            await self.limiter.acquire(path)
            resp = await self._http.get(path, params=params)

            if resp.status_code == 429:
                backoff = self.limiter.record_429(_retry_after(resp))
                if attempt + 1 < attempts:
                    continue  # acquire() will sleep through the cooldown
                raise ScryfallRateLimited(backoff)
            break

        if resp.status_code >= 400:
            raise ScryfallError(resp.status_code, _details(resp))

        self.limiter.record_success()
        data = resp.json()
        if cacheable:
            self.cache.set(key, data)
        return data

    async def download(
        self,
        url: str,
        dest: Path,
        progress: Callable[[int], None] | None = None,
        chunk_size: int = 1 << 20,
        raw: bool = False,
    ) -> int:
        """Stream a file (e.g. a bulk data dump on data.scryfall.io) to disk.

        Files on *.scryfall.io are not rate limited, but we still send our headers.
        raw=False decodes HTTP transfer compression; raw=True writes the bytes exactly as
        sent (used for .gz files we want to keep compressed). Returns bytes written.
        """
        written = 0
        async with self._http.stream("GET", url, headers=default_headers("*/*")) as resp:
            if resp.status_code >= 400:
                await resp.aread()
                raise ScryfallError(resp.status_code, _details(resp))
            with open(dest, "wb") as f:
                chunks = resp.aiter_raw(chunk_size) if raw else resp.aiter_bytes(chunk_size)
                async for chunk in chunks:
                    f.write(chunk)
                    written += len(chunk)
                    if progress:
                        progress(written)
        return written

    # Convenience wrappers -------------------------------------------------

    async def named(self, name: str, fuzzy: bool = True) -> dict:
        return await self.get("/cards/named", {"fuzzy" if fuzzy else "exact": name})

    async def random(self, q: str | None = None) -> dict:
        return await self.get("/cards/random", {"q": q})

    async def search(self, q: str, page: int = 1) -> dict:
        return await self.get("/cards/search", {"q": q, "page": page})

    async def autocomplete(self, q: str) -> dict:
        return await self.get("/cards/autocomplete", {"q": q})

    async def bulk_data_index(self) -> list[dict]:
        return (await self.get("/bulk-data"))["data"]


def _retry_after(resp: httpx.Response) -> float | None:
    try:
        return float(resp.headers["Retry-After"])
    except (KeyError, ValueError):
        return None


def _details(resp: httpx.Response) -> str:
    try:
        return resp.json().get("details", resp.text)
    except ValueError:
        return resp.text
