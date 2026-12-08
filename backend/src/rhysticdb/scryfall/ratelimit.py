"""Rate limiting and caching that follow Scryfall's rules.

From https://scryfall.com/docs/api/rate-limits:
  * /cards/search, /cards/named, /cards/random, /cards/collection: 2 requests/second
  * every other api.scryfall.com endpoint: 10 requests/second
  * files on *.scryfall.io (bulk data, images) are not rate limited
  * a 429 blocks access for 30 seconds, and ignoring 429s can get us banned
  * cache data for at least 24 hours
"""

from __future__ import annotations

import asyncio
import time
from collections import OrderedDict
from collections.abc import Hashable
from typing import Any

SLOW_ENDPOINTS = ("/cards/search", "/cards/named", "/cards/random", "/cards/collection")
SLOW_INTERVAL = 0.5  # 2 requests/second
FAST_INTERVAL = 0.1  # 10 requests/second
COOLDOWN_SECONDS = 30.0
MAX_COOLDOWN_SECONDS = 600.0


class Throttle:
    """Guarantees a minimum interval between calls, shared across concurrent tasks."""

    def __init__(self, interval: float):
        self.interval = interval
        self._lock = asyncio.Lock()
        self._next_allowed = 0.0

    async def wait(self) -> None:
        async with self._lock:
            delay = self._next_allowed - time.monotonic()
            if delay > 0:
                await asyncio.sleep(delay)
            self._next_allowed = time.monotonic() + self.interval


class RateLimiter:
    """Two throttles (slow and fast endpoint groups) plus a global 429 cooldown.

    Every 429 in a row doubles the cooldown (30s, 60s, 120s ... capped at 10 min),
    so if something is wrong we back off harder instead of hammering Scryfall.
    A successful request resets it.
    """

    def __init__(
        self,
        slow_interval: float = SLOW_INTERVAL,
        fast_interval: float = FAST_INTERVAL,
        cooldown: float = COOLDOWN_SECONDS,
        max_cooldown: float = MAX_COOLDOWN_SECONDS,
    ):
        self._slow = Throttle(slow_interval)
        self._fast = Throttle(fast_interval)
        self._base_cooldown = cooldown
        self._max_cooldown = max_cooldown
        self._cooldown_until = 0.0
        self._strikes = 0

    @staticmethod
    def is_slow(path: str) -> bool:
        return path.startswith(SLOW_ENDPOINTS)

    @property
    def cooldown_remaining(self) -> float:
        return max(0.0, self._cooldown_until - time.monotonic())

    async def acquire(self, path: str) -> None:
        """Wait for our turn. Callers must check cooldown_remaining first if they
        prefer to fail fast instead of sleeping through a cooldown."""
        if (remaining := self.cooldown_remaining) > 0:
            await asyncio.sleep(remaining)
        await (self._slow if self.is_slow(path) else self._fast).wait()

    def record_success(self) -> None:
        self._strikes = 0

    def record_429(self, retry_after: float | None = None) -> float:
        """Start a cooldown. Returns its length in seconds."""
        self._strikes += 1
        backoff = min(self._base_cooldown * 2 ** (self._strikes - 1), self._max_cooldown)
        if retry_after:
            backoff = max(backoff, retry_after)
        self._cooldown_until = max(self._cooldown_until, time.monotonic() + backoff)
        return backoff


class TTLCache:
    """Small in-memory cache with expiry and a size cap (least recently used goes first)."""

    def __init__(self, ttl: float, maxsize: int = 2048):
        self.ttl = ttl
        self.maxsize = maxsize
        self._data: OrderedDict[Hashable, tuple[float, Any]] = OrderedDict()

    def get(self, key: Hashable) -> Any | None:
        item = self._data.get(key)
        if item is None:
            return None
        stored_at, value = item
        if time.monotonic() - stored_at >= self.ttl:
            del self._data[key]
            return None
        self._data.move_to_end(key)
        return value

    def set(self, key: Hashable, value: Any) -> None:
        self._data[key] = (time.monotonic(), value)
        self._data.move_to_end(key)
        while len(self._data) > self.maxsize:
            self._data.popitem(last=False)

    def __len__(self) -> int:
        return len(self._data)
