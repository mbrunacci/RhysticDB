import gzip
import json

import httpx
import pytest
import respx

from rhysticdb.scryfall import RateLimiter, ScryfallClient
from rhysticdb.scryfall.bulk import BulkDataManager

BASE = "https://api.scryfall.com"
JSONL_URL = "https://data.scryfall.io/oracle-cards/oracle-cards-20261208100203.jsonl.gz"
JSON_URL = "https://data.scryfall.io/oracle-cards/oracle-cards-20261208.json"
CARDS = [{"name": "Rhystic Study"}, {"name": "Counterspell"}, {"name": "Delver of Secrets"}]
JSONL_GZ = gzip.compress("\n".join(json.dumps(c) for c in CARDS).encode() + b"\n")
UPDATED = "2026-12-08T10:02:03.576+00:00"


def current_entry(updated_at=UPDATED):
    """Shape of the live API as of December 2026."""
    return {
        "object": "bulk_data",
        "type": "oracle_cards",
        "updated_at": updated_at,
        "jsonl_download_uri": JSONL_URL,
        "compressed_size": len(JSONL_GZ),
    }


def legacy_entry(updated_at=UPDATED):
    """Shape documented before the JSONL switch."""
    return {"type": "oracle_cards", "updated_at": updated_at, "download_uri": JSON_URL, "size": 1}


def mock_index(*entries):
    return respx.get(f"{BASE}/bulk-data").mock(
        return_value=httpx.Response(200, json={"object": "list", "data": list(entries)})
    )


@pytest.fixture
async def mgr(tmp_path):
    client = ScryfallClient(limiter=RateLimiter(slow_interval=0, fast_interval=0), cache=None)
    client.cache.ttl = 0  # always re-fetch the index in tests
    yield BulkDataManager(client, data_dir=tmp_path)
    await client.aclose()


@respx.mock
async def test_downloads_current_jsonl_gz_format(mgr):
    mock_index(current_entry())
    route = respx.get(JSONL_URL).mock(return_value=httpx.Response(200, content=JSONL_GZ))

    result = await mgr.download("oracle_cards")

    assert result.downloaded and result.records == 3
    assert result.path.name == "oracle_cards.jsonl.gz"
    assert result.path.read_bytes() == JSONL_GZ  # stored compressed, untouched
    assert mgr.load("oracle_cards") == CARDS
    meta = json.loads(mgr.meta_path("oracle_cards").read_text())
    assert meta["updated_at"] == UPDATED and meta["format"] == "jsonl.gz"
    assert route.calls.last.request.headers["User-Agent"].startswith("RhysticDB/")


@respx.mock
async def test_legacy_json_array_still_works(mgr):
    mock_index(legacy_entry())
    respx.get(JSON_URL).mock(return_value=httpx.Response(200, json=CARDS))
    result = await mgr.download("oracle_cards")
    assert result.path.name == "oracle_cards.json"
    assert list(mgr.iter_records("oracle_cards")) == CARDS


@respx.mock
async def test_skips_when_up_to_date_unless_forced(mgr):
    mock_index(current_entry())
    route = respx.get(JSONL_URL).mock(return_value=httpx.Response(200, content=JSONL_GZ))

    await mgr.download("oracle_cards")
    assert not (await mgr.download("oracle_cards")).downloaded
    assert route.call_count == 1

    assert (await mgr.download("oracle_cards", force=True)).downloaded
    assert route.call_count == 2


@respx.mock
async def test_corrupt_download_keeps_previous_file(mgr):
    mock_index(current_entry())
    respx.get(JSONL_URL).mock(
        side_effect=[
            httpx.Response(200, content=JSONL_GZ),
            httpx.Response(200, content=JSONL_GZ[: len(JSONL_GZ) // 2]),  # cut off
        ]
    )
    await mgr.download("oracle_cards")
    with pytest.raises(ValueError, match="corrupt or incomplete"):
        await mgr.download("oracle_cards", force=True)
    assert mgr.load("oracle_cards") == CARDS
    assert not list(mgr.dir.glob("*.part"))


@respx.mock
async def test_error_page_is_rejected(mgr):
    mock_index(current_entry())
    respx.get(JSONL_URL).mock(return_value=httpx.Response(200, text="<html>oops</html>"))
    with pytest.raises(ValueError, match="not JSON"):
        await mgr.download("oracle_cards")


@respx.mock
async def test_missing_download_url_gives_clear_error(mgr):
    mock_index({"type": "oracle_cards", "updated_at": UPDATED, "some_new_field": "x"})
    with pytest.raises(ValueError, match="no download URL.*some_new_field"):
        await mgr.download("oracle_cards")


@respx.mock
async def test_unknown_type(mgr):
    mock_index(current_entry())
    with pytest.raises(ValueError, match="Unknown bulk data type"):
        await mgr.download("nonsense")
