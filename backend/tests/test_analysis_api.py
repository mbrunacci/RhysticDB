import pytest
from fastapi.testclient import TestClient

from rhysticdb import db
from rhysticdb.cards.repo import import_cards
from rhysticdb.cards.tags import import_tags
from rhysticdb.config import settings
from rhysticdb.main import app
from rhysticdb.meta.importer import import_tournament
from rhysticdb.meta.schema import init_meta

from .fake_cards import ALL, TAGS
from .test_model import BURN, TEMPO, legacy_event


@pytest.fixture
def client():
    conn = db.connect(settings.db_path)
    db.init_db(conn)
    init_meta(conn)
    import_cards(conn, ALL)
    import_tags(conn, TAGS)
    for i in range(3):
        import_tournament(conn, legacy_event(i, [BURN, TEMPO] * 5), source="mtgodecklistcache")
    conn.close()
    with TestClient(app) as c:
        yield c


def make_deck(client, fmt="legacy", text="4 Lightning Bolt\n20 Mountain"):
    return client.post(
        "/api/collections", json={"kind": "deck", "name": "D", "format": fmt, "list": text}
    ).json()


def test_meta_status(client):
    (row,) = client.get("/api/meta/status").json()
    assert row["format"] == "legacy" and row["name"] == "Legacy" and row["lists"] == 30


def test_suggestions(client):
    deck = make_deck(client)
    r = client.get(f"/api/collections/{deck['id']}/suggestions").json()
    assert r["available"] and not r["empty"] and r["decks"] == 30
    names = {s["name"] for s in r["suggestions"]}
    assert {"Fire // Ice", "Relentless Rats"} <= names and "Mountain" not in names
    assert r["comparison"]["per"] == 60 and r["comparison"]["rows"]
    assert r["sources"][0]["name"] == "MTGODecklistCache" and r["sources"][0]["events"] == 3
    assert r["synergy"]["synergy"] is not None


def test_no_data_for_format(client):
    deck = make_deck(client, fmt="modern")
    r = client.get(f"/api/collections/{deck['id']}/suggestions").json()
    assert r == {"available": False, "format": "modern", "formats_with_data": ["legacy"]}
    other = client.get(f"/api/collections/{deck['id']}/suggestions", params={"format": "legacy"})
    assert other.json()["available"] is True  # another format can be chosen


def test_empty_deck_and_missing_deck(client):
    deck = make_deck(client, text="")
    r = client.get(f"/api/collections/{deck['id']}/suggestions").json()
    assert r["available"] and r["empty"]
    assert client.get("/api/collections/999/suggestions").status_code == 404


def test_archetypes_endpoint(client):
    r = client.get("/api/meta/legacy/archetypes").json()
    assert r == {"format": "legacy", "built_at": None, "archetypes": []}
    assert client.get("/api/meta/nonsense/archetypes").status_code == 404

    from rhysticdb import db
    from rhysticdb.analysis import archetypes as arch
    from rhysticdb.config import settings

    conn = db.connect(settings.db_path)
    params = arch.Params(min_card_decks=1, min_cluster_size=5, min_samples=3)
    arch.save(conn, arch.build(conn, "legacy", params))
    conn.close()
    r = client.get("/api/meta/legacy/archetypes").json()
    assert r["decks"] == 30 and len(r["archetypes"]) == 2 and r["other"] == 0
    assert {c["name"] for a in r["archetypes"] for c in a["cards"]} >= {"Lightning Bolt"}
    deck = make_deck(client)
    s = client.get(f"/api/collections/{deck['id']}/suggestions").json()
    assert s["archetypes"][0]["fits"] and "Lightning Bolt" in s["archetypes"][0]["label"]


def test_winrates_endpoints(client):
    assert client.get("/api/meta/nope/winrates").status_code == 404
    # no archetypes built in the test DB: a clear 404, not a crash
    assert client.get("/api/meta/modern/winrates").status_code == 404
    assert client.get("/api/meta/modern/archetypes/1/cards").status_code == 404
