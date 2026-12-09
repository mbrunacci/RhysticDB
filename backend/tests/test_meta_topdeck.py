from datetime import datetime, timezone

import httpx
import pytest
import respx

from rhysticdb.meta.topdeck import TopDeckClient, TopDeckError

URL = "https://topdeck.gg/api/v2/tournaments"
START = datetime(2026, 11, 1, tzinfo=timezone.utc)
END = datetime(2026, 11, 8, tzinfo=timezone.utc)


def client():
    return TopDeckClient("secret-key", search_interval=0)


@respx.mock
async def test_search_sends_key_and_body():
    route = respx.post(URL).mock(return_value=httpx.Response(200, json=[{"TID": "x"}]))
    async with client() as c:
        assert await c.search("modern", START, END, participant_min=16) == [{"TID": "x"}]
    req = route.calls.last.request
    assert req.headers["Authorization"] == "secret-key"
    assert req.headers["User-Agent"].startswith("RhysticDB/")
    body = __import__("json").loads(req.content)
    assert body["format"] == "Modern" and body["game"] == "Magic: The Gathering"
    assert body["start"] == int(START.timestamp()) and body["participantMin"] == 16
    assert body["rounds"] is True and "decklist" in body["players"]


@respx.mock
async def test_429_waits_and_retries_once():
    route = respx.post(URL).mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "1"}, json={}),
            httpx.Response(200, json=[]),
        ]  # fmt: skip
    )
    async with client() as c:
        assert await c.search("modern", START, END) == []
    assert route.call_count == 2


@respx.mock
async def test_daily_budget_is_not_waited_out():
    respx.post(URL).mock(return_value=httpx.Response(429, json={"retryAfterSeconds": 7200}))
    async with client() as c:
        with pytest.raises(TopDeckError, match="daily budget"):
            await c.search("modern", START, END)


@respx.mock
async def test_bad_key():
    respx.post(URL).mock(return_value=httpx.Response(401, json={"error": "no"}))
    async with client() as c:
        with pytest.raises(TopDeckError, match="API key"):
            await c.search("modern", START, END)


def test_missing_key():
    with pytest.raises(TopDeckError):
        TopDeckClient("")
