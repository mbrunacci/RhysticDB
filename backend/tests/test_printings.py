import pytest
from fastapi.testclient import TestClient

from rhysticdb import db
from rhysticdb.cards.printings import (
    available,
    basics,
    find,
    for_card,
    import_printings,
    set_basic_default,
    status,
)
from rhysticdb.cards.repo import import_cards
from rhysticdb.config import settings
from rhysticdb.decks import service
from rhysticdb.decks.parser import parse_list
from rhysticdb.main import app

from .fake_cards import ALL


def _printing(pid, oracle_id, set_code, number, released, prices, **extra):
    return {
        "object": "card", "id": pid, "oracle_id": oracle_id, "name": oracle_id,
        "set": set_code, "set_name": f"Set {set_code}", "collector_number": number,
        "released_at": released, "rarity": "common", "finishes": ["nonfoil", "foil"],
        "image_uris": {"normal": f"https://img/{pid}.jpg", "small": f"https://img/s{pid}.jpg"},
        "prices": prices, **extra,
    }  # fmt: skip


PRINTINGS = [
    _printing("bolt-m10", "bolt", "m10", "146", "2009-07-17", {"usd": "2.10", "usd_foil": "9.00"}),
    _printing("bolt-2x2", "bolt", "2x2", "117", "2022-07-08", {"usd": "1.25", "eur": "0.90"}),
    _printing("bolt-foil", "bolt", "sld", "7", "2021-01-01", {"usd_foil": "15.00"}),
    _printing("bolt-arena", "bolt", "ha1", "1", "2023-01-01", {"usd": "0.01"}, digital=True),
    _printing("mtn-1", "mountain", "m10", "242", "2009-07-17", {"usd": "0.05"}),
    _printing("mtn-2", "mountain", "unf", "238", "2022-10-07", {"usd": "3.00"}),
    _printing("goblin-tok", "goblintoken", "tm10", "1", "2009-07-17", {}, layout="token"),
]


@pytest.fixture
def pconn(conn):
    import_printings(conn, PRINTINGS, "2026-12-15T10:00:00+00:00")
    return conn


def test_import_keeps_paper_printings_only(pconn):
    assert status(pconn)["count"] == 5  # no Arena-only printing, no token
    bolts = for_card(pconn, "bolt")
    assert [p["set_code"] for p in bolts] == ["2X2", "SLD", "M10"]  # newest first
    assert bolts[0]["prices"] == {"usd": 1.25, "eur": 0.9, "tix": None}
    assert bolts[1]["prices"]["usd"] == 15.0  # foil-only printing: its foil price
    assert find(pconn, "bolt", "2x2", "117") == "bolt-2x2"
    assert find(pconn, "bolt", "M10") == "bolt-m10"
    assert find(pconn, "bolt", "XXX") is None


def test_deck_prices_and_chosen_printing(pconn):
    deck = service.create(pconn, "deck", "Burn", "modern")["id"]
    service.add_card(pconn, deck, name="Lightning Bolt", quantity=4)
    service.add_card(pconn, deck, name="Mountain", quantity=10)
    service.add_card(pconn, deck, name="Æther Vial", quantity=1, board="maybe")
    d = service.detail(pconn, deck)
    bolt = next(c for c in d["cards"] if c["name"] == "Lightning Bolt")
    assert d["printings"] and bolt["printing"] is None and bolt["printing_count"] == 3
    assert bolt["prices"]["usd"] == 1.25  # cheapest printing
    assert d["prices"]["usd"] == 4 * 1.25 + 10 * 0.05  # maybeboard not counted
    assert d["prices"]["eur"] == 3.6 and d["prices"]["eur_missing"] == 10

    service.set_card(pconn, deck, "bolt", "main", printing_id="bolt-m10")
    bolt = next(c for c in service.detail(pconn, deck)["cards"] if c["name"] == "Lightning Bolt")
    assert bolt["printing"]["set_code"] == "M10" and bolt["prices"]["usd"] == 2.10
    assert bolt["image_normal"] == "https://img/bolt-m10.jpg"

    service.set_card(pconn, deck, "bolt", "main", new_board="side")  # moves with the card
    moved = [c for c in service.detail(pconn, deck)["cards"] if c["board"] == "side"]
    assert moved[0]["printing"]["id"] == "bolt-m10"
    assert "4 Lightning Bolt (M10) 146" in service.export_text(pconn, deck)
    copy = service.duplicate(pconn, deck)["id"]
    assert "(M10) 146" in service.export_text(pconn, copy)

    with pytest.raises(service.InvalidRequest):
        service.set_card(pconn, deck, "bolt", "side", printing_id="mtn-1")  # another card
    service.set_card(pconn, deck, "bolt", "side", printing_id="")
    assert "(M10)" not in service.export_text(pconn, deck)


def test_default_basic_lands(pconn):
    deck = service.create(pconn, "deck", "Lands", None)["id"]
    service.add_card(pconn, deck, name="Mountain", quantity=10)
    service.add_card(pconn, deck, name="Lightning Bolt", quantity=4)

    def mountain():
        cards = service.detail(pconn, deck)["cards"]
        return next(c for c in cards if c["name"] == "Mountain")

    assert mountain()["printing"] is None
    set_basic_default(pconn, "mountain", "mtn-2")
    assert mountain()["printing"]["id"] == "mtn-2" and mountain()["printing"]["is_default"]
    assert mountain()["image_normal"] == "https://img/mtn-2.jpg"
    assert mountain()["prices"]["usd"] == 3.0
    assert "10 Mountain (UNF) 238" in service.export_text(pconn, deck)
    (basic,) = basics(pconn)
    assert basic["name"] == "Mountain" and basic["printing"]["set_code"] == "UNF"

    service.set_card(pconn, deck, "mountain", "main", printing_id="mtn-1")  # the deck's own wins
    assert mountain()["printing"]["id"] == "mtn-1" and not mountain()["printing"]["is_default"]
    service.set_card(pconn, deck, "mountain", "main", printing_id="")
    assert mountain()["printing"]["id"] == "mtn-2"

    for oracle_id, printing in (("bolt", "bolt-m10"), ("mountain", "bolt-m10"), ("mountain", "x")):
        with pytest.raises(ValueError):
            set_basic_default(pconn, oracle_id, printing)
    set_basic_default(pconn, "mountain", None)
    assert mountain()["printing"] is None


def test_default_basics_api():
    with TestClient(app) as client:
        assert client.get("/api/settings/basics").json() == {"available": False, "basics": []}
        conn = db.connect(settings.db_path)
        import_cards(conn, ALL)
        import_printings(conn, PRINTINGS, "2026-12-15T10:00:00+00:00")
        conn.close()
        url = "/api/settings/basics/mountain"
        r = client.put(url, json={"printing_id": "mtn-2"}).json()
        assert r["available"] and r["basics"][0]["printing"]["id"] == "mtn-2"
        assert client.put(url, json={"printing_id": "nope"}).status_code == 400
        assert client.put(url, json={"printing_id": None}).json()["basics"][0]["printing"] is None


def test_pasted_list_picks_printings(pconn):
    parsed = parse_list("4 Lightning Bolt (2X2) 117\n2 Mountain [M10]\n1 Fire // Ice")
    assert [(e.name, e.set_code, e.collector_number) for e in parsed.entries] == [
        ("Lightning Bolt", "2X2", "117"),
        ("Mountain", "M10", None),
        ("Fire // Ice", None, None),
    ]
    deck = service.create(pconn, "deck", "Paste", None)["id"]
    service.import_text(pconn, deck, "4 Lightning Bolt (2X2) 117\n2 Mountain (M10) 242")
    chosen = {c["name"]: c["printing"]["id"] for c in service.detail(pconn, deck)["cards"]}
    assert chosen == {"Lightning Bolt": "bolt-2x2", "Mountain": "mtn-1"}


def test_without_printings_nothing_changes(conn):
    assert not available(conn)
    deck = service.create(conn, "deck", "Plain", None)["id"]
    service.add_card(conn, deck, name="Lightning Bolt")
    d = service.detail(conn, deck)
    assert d["printings"] is False and "prices" not in d and "prices" not in d["cards"][0]
    assert service.export_text(conn, deck) == "1 Lightning Bolt\n"


def test_printings_api():
    with TestClient(app) as client:
        conn = db.connect(settings.db_path)
        import_cards(conn, ALL)
        import_printings(conn, PRINTINGS, "2026-12-15T10:00:00+00:00")
        conn.close()
        assert client.get("/api/cards/printings/status").json()["count"] == 5
        found = client.get("/api/cards/local/bolt/printings").json()
        assert [p["id"] for p in found] == ["bolt-2x2", "bolt-foil", "bolt-m10"]
        deck = client.post("/api/collections", json={"kind": "deck", "name": "D"}).json()["id"]
        client.post(f"/api/collections/{deck}/cards", json={"name": "Lightning Bolt"})
        r = client.patch(
            f"/api/collections/{deck}/cards/main/bolt", json={"printing_id": "bolt-2x2"}
        )
        assert r.status_code == 200 and r.json()["cards"][0]["printing"]["set_code"] == "2X2"
        r = client.patch(f"/api/collections/{deck}/cards/main/bolt", json={"printing_id": "mtn-1"})
        assert r.status_code == 400
