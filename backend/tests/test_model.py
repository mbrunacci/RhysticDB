import pytest

from rhysticdb import db
from rhysticdb.analysis.model import ModelCache
from rhysticdb.meta.importer import import_tournament
from rhysticdb.meta.schema import init_meta


def legacy_event(i: int, lists: list[dict]) -> dict:
    return {
        "TID": f"t{i}",
        "format": "Legacy",
        "standings": [
            {
                "id": f"{i}-{n}",
                "name": f"P{n}",
                "deckObj": {"Mainboard": {k: {"count": v} for k, v in deck.items()}},
            }
            for n, deck in enumerate(lists)
        ],  # fmt: skip
        "rounds": [],
    }


BURN = {"Lightning Bolt": 4, "Fire // Ice": 2, "Relentless Rats": 4, "Mountain": 20}
TEMPO = {"Delver of Secrets": 4, "Counterspell": 4, "Æther Vial": 4, "Mountain": 18}


@pytest.fixture
def mconn(conn):
    init_meta(conn)
    for i in range(3):
        import_tournament(conn, legacy_event(i, [BURN, TEMPO] * 5))
    return conn


def test_analyse(mconn):
    model = ModelCache().get(mconn, "legacy")
    result = model.analyse(mconn, {"bolt": 4, "mountain": 20, "dwarves": 4})
    assert result["decks"] == 30
    names = [s["name"] for s in result["suggestions"]]
    assert names[:2] == ["Fire // Ice", "Relentless Rats"] or names[:2] == [
        "Relentless Rats",
        "Fire // Ice",
    ]
    assert "Mountain" not in names  # basic lands are never suggested
    top = result["suggestions"][0]
    assert top["because"][0] == "Lightning Bolt" and 0 < top["share"] <= 1
    assert 0 < top["competitive"] <= 100 and top["on_theme"] is not None
    assert all(b != "Mountain" for s in result["suggestions"] for b in s["because"])
    assert result["unplayed"] == [{"oracle_id": "dwarves", "name": "Seven Dwarves"}]
    assert result["comparison"]["rows"]


def test_cache_rebuilds_when_data_changes(mconn):
    cache = ModelCache()
    first = cache.get(mconn, "legacy")
    assert cache.get(mconn, "legacy") is first  # reused
    import_tournament(mconn, legacy_event(9, [BURN]))
    second = cache.get(mconn, "legacy")
    assert second is not first and len(second.decks) == 31
    db.set_state(mconn, "x", "y")  # unrelated changes don't matter
    mconn.execute("UPDATE tags SET hidden = 1 WHERE id = 't-spot'")
    assert cache.get(mconn, "legacy") is not second  # tag visibility does


def test_gap_actions(mconn):
    model = ModelCache().get(mconn, "legacy")
    # Burn without Lightning Bolt, padded with lands: too many lands, too little removal
    result = model.analyse(mconn, {"fireice": 2, "rats": 4, "mountain": 30})
    gaps = {g["label"]: g for g in result["gaps"]}
    assert 0 < len(gaps) <= 5
    assert all(g["outside"] > 0 for g in gaps.values())
    lands = gaps["Lands"]
    assert lands["direction"] == "reduce"
    assert [c["name"] for c in lands["cards"]] == ["Mountain"] and lands["cards"][0][
        "quantity"
    ] == 30
    # Lightning Bolt fills what's missing (a 1-drop, spot removal...)
    spot = next(g for g in gaps.values() if g["direction"] == "increase")
    assert spot["cards"][0]["name"] == "Lightning Bolt"
    bolt = next(s for s in result["suggestions"] if s["name"] == "Lightning Bolt")
    assert spot["label"] in bolt["fills"]
