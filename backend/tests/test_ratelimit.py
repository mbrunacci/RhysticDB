import time

from rhysticdb.scryfall.ratelimit import RateLimiter, TTLCache


async def test_slow_endpoints_are_spaced():
    limiter = RateLimiter(slow_interval=0.05, fast_interval=0.0)
    start = time.monotonic()
    for _ in range(4):
        await limiter.acquire("/cards/named")
    # first call is immediate, then 3 gaps of 0.05s
    assert time.monotonic() - start >= 0.14


async def test_fast_and_slow_groups_are_independent():
    limiter = RateLimiter(slow_interval=1.0, fast_interval=0.0)
    await limiter.acquire("/cards/search")
    start = time.monotonic()
    await limiter.acquire("/sets")  # must not wait behind the slow group
    assert time.monotonic() - start < 0.1


def test_endpoint_classification():
    assert RateLimiter.is_slow("/cards/search")
    assert RateLimiter.is_slow("/cards/collection")
    assert not RateLimiter.is_slow("/cards/autocomplete")
    assert not RateLimiter.is_slow("/bulk-data")


def test_repeated_429s_escalate_and_success_resets():
    limiter = RateLimiter(cooldown=30, max_cooldown=100)
    assert limiter.record_429() == 30
    assert limiter.record_429() == 60
    assert limiter.record_429() == 100  # capped
    limiter.record_success()
    assert limiter.record_429() == 30


def test_retry_after_header_is_respected():
    limiter = RateLimiter(cooldown=30)
    assert limiter.record_429(retry_after=45) == 45
    assert limiter.cooldown_remaining > 40


def test_cache_expiry_and_eviction():
    cache = TTLCache(ttl=60, maxsize=2)
    cache.set("a", 1)
    cache.set("b", 2)
    cache.get("a")  # a is now most recently used
    cache.set("c", 3)  # evicts b
    assert cache.get("a") == 1 and cache.get("b") is None and cache.get("c") == 3

    expired = TTLCache(ttl=0)
    expired.set("x", 1)
    assert expired.get("x") is None
