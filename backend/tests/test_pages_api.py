"""The browsing pages: tournament decks, archetypes, card pages and deck comparisons."""

from rhysticdb import db
from rhysticdb.analysis import archetypes as arch
from rhysticdb.config import settings

from .test_analysis_api import client, make_deck  # noqa: F401 (fixture)


def build_archetypes():
    conn = db.connect(settings.db_path)
    params = arch.Params(min_card_decks=1, min_cluster_size=5, min_samples=3)
    arch.save(conn, arch.build(conn, "legacy", params))
    conn.close()


def first_deck_id(client):  # noqa: F811
    conn = db.connect(settings.db_path)
    (deck_id,) = conn.execute("SELECT MIN(id) FROM meta_decks WHERE has_list = 1").fetchone()
    conn.close()
    return deck_id


def test_meta_deck(client):  # noqa: F811
    deck_id = first_deck_id(client)
    d = client.get(f"/api/meta/decks/{deck_id}").json()
    assert d["format"] == "legacy" and d["counts"]["main"] > 0
    assert d["cards"][0]["name"] and d["event"]["source"] == "mtgodecklistcache"
    assert d["sources"][0]["name"] == "MTGODecklistCache"
    assert d["archetype"] is None  # none built yet
    assert client.get("/api/meta/decks/99999").status_code == 404


def test_archetype_page_and_card_page(client):  # noqa: F811
    assert client.get("/api/meta/legacy/archetypes/1").status_code == 404
    build_archetypes()
    listing = client.get("/api/meta/legacy/archetypes").json()["archetypes"]
    aid = next(a["id"] for a in listing if "Lightning Bolt" in a["label"])
    a = client.get(f"/api/meta/legacy/archetypes/{aid}").json()
    assert a["decks"] == 15 and len(a["lists"]) == 15
    bolt = next(c for c in a["typical"] if c["name"] == "Lightning Bolt")
    assert bolt["share"] == 1 and bolt["copies"] == 4
    d = client.get(f"/api/meta/decks/{a['lists'][0]['id']}").json()
    assert d["archetype"]["id"] == aid

    card = client.get(f"/api/cards/{bolt['oracle_id']}/meta").json()
    assert card["format"] == "legacy" and card["decks"] == 15 and card["copies"] == 4
    assert card["archetypes"][0]["id"] == aid and card["archetypes"][0]["of_archetype"] == 1
    assert card["formats"][0] == {"format": "legacy", "decks": 15, "legality": "legal"}
    assert client.get("/api/cards/not-a-card/meta").status_code == 404


def test_compare(client):  # noqa: F811
    mine = make_deck(client)
    other = make_deck(client, text="4 Lightning Bolt\n4 Fire // Ice\n16 Mountain")
    r = client.get("/api/compare", params={"a": f"c:{mine['id']}", "b": f"c:{other['id']}"})
    r = r.json()
    assert [s["name"] for s in r["sides"]] == ["D", "D"]
    rows = {x["key"]: x for x in r["rows"]}
    assert rows["lands"]["a"] == 50.0 and rows["lands"]["b"] == 40.0  # per 60 cards
    assert r["rows"][0]["group"] == "basics" and r["rows"][-1]["group"] == "tags"

    build_archetypes()
    aid = client.get("/api/meta/legacy/archetypes").json()["archetypes"][0]["id"]
    r = client.get("/api/compare", params={"a": f"c:{mine['id']}", "b": f"a:legacy:{aid}"})
    side = r.json()["sides"][1]
    assert side["kind"] == "archetype average" and side["lists"] == 15
    deck_id = first_deck_id(client)
    r = client.get("/api/compare", params={"a": f"c:{mine['id']}", "b": f"m:{deck_id}"})
    assert r.json()["sides"][1]["kind"] == "tournament deck"
    assert client.get("/api/compare", params={"a": "x:1", "b": "c:1"}).status_code == 400
