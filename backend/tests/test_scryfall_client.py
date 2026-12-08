import httpx
import pytest
import respx

from rhysticdb.scryfall.client import ScryfallClient, ScryfallError

BASE = "https://api.scryfall.com"


@pytest.fixture
async def client():
    c = ScryfallClient()
    yield c
    await c.aclose()


@respx.mock
async def test_sends_required_headers(client):
    route = respx.get(f"{BASE}/cards/named").mock(
        return_value=httpx.Response(200, json={"name": "Rhystic Study"})
    )
    await client.named("rhystic study")
    req = route.calls.last.request
    assert req.headers["User-Agent"].startswith("RhysticDB/")
    assert req.headers["Accept"] == "application/json"


@respx.mock
async def test_caches_responses(client):
    route = respx.get(f"{BASE}/cards/named").mock(
        return_value=httpx.Response(200, json={"name": "Rhystic Study"})
    )
    await client.named("rhystic study")
    await client.named("rhystic study")
    assert route.call_count == 1


@respx.mock
async def test_429_raises(client):
    respx.get(f"{BASE}/cards/named").mock(return_value=httpx.Response(429, json={}))
    with pytest.raises(ScryfallError) as exc:
        await client.named("anything")
    assert exc.value.status == 429
