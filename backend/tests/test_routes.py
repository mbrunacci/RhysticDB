import httpx
import respx
from fastapi.testclient import TestClient

from rhysticdb.main import app

BASE = "https://api.scryfall.com"

RHYSTIC = {
    "id": "abc",
    "oracle_id": "def",
    "name": "Rhystic Study",
    "mana_cost": "{2}{U}",
    "cmc": 3.0,
    "type_line": "Enchantment",
    "oracle_text": "Whenever an opponent casts a spell, you may draw a card.",
    "colors": ["U"],
    "color_identity": ["U"],
    "keywords": [],
    "legalities": {"modern": "legal", "standard": "not_legal"},
    "set_name": "Prophecy",
    "rarity": "common",
    "artist": "Terese Nielsen",
    "image_uris": {"normal": "https://cards.scryfall.io/normal/front/x.jpg"},
    "scryfall_uri": "https://scryfall.com/card/x",
}

DFC = {
    "name": "Delver of Secrets // Insectile Aberration",
    "type_line": "Creature // Creature",
    "card_faces": [
        {"mana_cost": "{U}", "oracle_text": "Front text", "image_uris": {"normal": "front.jpg"}},
        {"mana_cost": "", "oracle_text": "Flying", "image_uris": {"normal": "back.jpg"}},
    ],
}


@respx.mock
def test_named_returns_summary():
    respx.get(f"{BASE}/cards/named").mock(return_value=httpx.Response(200, json=RHYSTIC))
    with TestClient(app) as client:
        r = client.get("/api/cards/named", params={"name": "rhystic"})
    assert r.status_code == 200
    body = r.json()
    assert body["name"] == "Rhystic Study"
    assert body["image"].endswith("x.jpg")
    assert body["legalities"]["modern"] == "legal"


@respx.mock
def test_double_faced_card_uses_front_image():
    respx.get(f"{BASE}/cards/named").mock(return_value=httpx.Response(200, json=DFC))
    with TestClient(app) as client:
        body = client.get("/api/cards/named", params={"name": "delver"}).json()
    assert body["image"] == "front.jpg"
    assert "Flying" in body["oracle_text"]


@respx.mock
def test_not_found_is_passed_through():
    respx.get(f"{BASE}/cards/named").mock(
        return_value=httpx.Response(404, json={"details": "No card found"})
    )
    with TestClient(app) as client:
        r = client.get("/api/cards/named", params={"name": "zzzz"})
    assert r.status_code == 404
    assert r.json()["detail"] == "No card found"


def test_frontend_is_served():
    with TestClient(app) as client:
        r = client.get("/")
    assert r.status_code == 200
    assert "RhysticDB" in r.text
