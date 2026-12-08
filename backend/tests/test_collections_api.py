import pytest
from fastapi.testclient import TestClient

from rhysticdb import db
from rhysticdb.cards.repo import import_cards
from rhysticdb.config import settings
from rhysticdb.main import app

from .fake_cards import ALL


@pytest.fixture
def client():
    with TestClient(app) as c:
        conn = db.connect(settings.db_path)
        import_cards(conn, ALL)
        conn.close()
        yield c


def test_full_deck_flow(client):
    r = client.post(
        "/api/collections",
        json={
            "kind": "deck",
            "name": "Burn",
            "format": "modern",
            "list": "4 Lightning Bolt\n1 Counterspell",
        },
    )
    assert r.status_code == 201
    deck = r.json()
    assert deck["counts"]["main"] == 4
    assert deck["import_report"]["rejected"][0]["name"] == "Counterspell"

    deck_id = deck["id"]
    r = client.post(f"/api/collections/{deck_id}/cards", json={"name": "Mountain", "quantity": 20})
    assert r.json()["collection"]["counts"]["main"] == 24

    r = client.post(f"/api/collections/{deck_id}/cards", json={"oracle_id": "cspell"})
    assert r.status_code == 409 and "not legal in Modern" in r.json()["detail"]

    r = client.patch(
        f"/api/collections/{deck_id}/cards/main/bolt", json={"quantity": 2, "new_board": "side"}
    )
    assert r.json()["counts"] == {"main": 20, "side": 2, "maybe": 0}

    r = client.delete(f"/api/collections/{deck_id}/cards/side/bolt")
    assert r.json()["counts"]["side"] == 0

    assert client.get(f"/api/collections/{deck_id}/export").text == "20 Mountain\n"

    r = client.patch(f"/api/collections/{deck_id}", json={"under_construction": True})
    assert r.json()["active"] is True
    assert client.get("/api/active").json()["id"] == deck_id

    assert client.delete(f"/api/collections/{deck_id}").status_code == 204
    assert client.get(f"/api/collections/{deck_id}").status_code == 404
    assert client.get("/api/active").json() is None


def test_library_listing_and_counts(client):
    client.post(
        "/api/collections",
        json={"kind": "deck", "name": "D", "list": "4 Lightning Bolt\nSB: 1 Mountain"},
    )
    client.post("/api/collections", json={"kind": "cube", "name": "C"})
    decks = client.get("/api/collections", params={"kind": "deck"}).json()
    assert [(d["name"], d["main_count"], d["side_count"]) for d in decks] == [("D", 4, 1)]
    assert len(client.get("/api/collections").json()) == 2


def test_set_active_and_add_from_search(client):
    deck = client.post(
        "/api/collections", json={"kind": "deck", "name": "D", "format": "pauper"}
    ).json()
    r = client.put("/api/active", json={"collection_id": deck["id"]})
    assert r.json()["under_construction"] is True
    r = client.post(
        f"/api/collections/{deck['id']}/cards", json={"oracle_id": "delver", "quantity": 1}
    )
    assert r.json()["added"]["name"] == "Delver of Secrets // Insectile Aberration"
    assert client.put("/api/active", json={"collection_id": None}).json() is None


def test_bad_requests(client):
    assert client.post("/api/collections", json={"kind": "binder", "name": "x"}).status_code == 422
    assert (
        client.post(
            "/api/collections", json={"kind": "deck", "name": "x", "format": "edh"}
        ).status_code
        == 400
    )
    assert client.get("/api/collections/999").status_code == 404


def test_meta_endpoints(client):
    assert {"key": "pauper", "name": "Pauper"} in client.get("/api/formats").json()
    assert client.get("/api/carddb/status").json()["count"] == 9
    assert (
        client.get("/api/cards/local/autocomplete", params={"q": "delv"}).json()[0]["oracle_id"]
        == "delver"
    )
