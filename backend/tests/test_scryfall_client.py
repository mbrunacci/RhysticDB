import httpx
import pytest
import respx

from rhysticdb.scryfall import RateLimiter, ScryfallClient, ScryfallRateLimited

BASE = "https://api.scryfall.com"
CARD = {"name": "Rhystic Study"}


def make_client(**kwargs):
    limiter = RateLimiter(slow_interval=0, fast_interval=0, cooldown=0.05)
    return ScryfallClient(limiter=limiter, **kwargs)


@respx.mock
async def test_sends_required_headers():
    route = respx.get(f"{BASE}/cards/named").mock(return_value=httpx.Response(200, json=CARD))
    async with make_client() as client:
        await client.named("rhystic study")
    req = route.calls.last.request
    assert req.headers["User-Agent"].startswith("RhysticDB/")
    assert req.headers["Accept"] == "application/json"


@respx.mock
async def test_caches_responses_but_not_random():
    named = respx.get(f"{BASE}/cards/named").mock(return_value=httpx.Response(200, json=CARD))
    rnd = respx.get(f"{BASE}/cards/random").mock(return_value=httpx.Response(200, json=CARD))
    async with make_client() as client:
        await client.named("rhystic study")
        await client.named("rhystic study")
        await client.random()
        await client.random()
    assert named.call_count == 1
    assert rnd.call_count == 2


@respx.mock
async def test_429_fails_fast_and_stops_calling_scryfall():
    route = respx.get(f"{BASE}/cards/named").mock(return_value=httpx.Response(429))
    limiter = RateLimiter(slow_interval=0, fast_interval=0, cooldown=30)
    async with ScryfallClient(limiter=limiter) as client:
        with pytest.raises(ScryfallRateLimited):
            await client.named("a")
        with pytest.raises(ScryfallRateLimited):
            await client.named("b")  # during cooldown: no request at all
    assert route.call_count == 1


@respx.mock
async def test_wait_mode_sleeps_through_cooldown_and_retries():
    route = respx.get(f"{BASE}/cards/named").mock(
        side_effect=[httpx.Response(429), httpx.Response(200, json=CARD)]
    )
    async with make_client(wait_on_rate_limit=True) as client:
        assert (await client.named("rhystic"))["name"] == "Rhystic Study"
    assert route.call_count == 2


@respx.mock
async def test_wait_mode_gives_up_after_one_retry():
    route = respx.get(f"{BASE}/cards/named").mock(return_value=httpx.Response(429))
    async with make_client(wait_on_rate_limit=True) as client:
        with pytest.raises(ScryfallRateLimited):
            await client.named("rhystic")
    assert route.call_count == 2
