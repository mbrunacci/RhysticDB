import pytest

from rhysticdb.decks import service
from rhysticdb.decks.formats import copy_limit

from .fake_cards import BOLT, DWARVES, MOUNTAIN, RATS


def test_copy_limits():
    assert copy_limit(BOLT) == 4
    assert copy_limit(MOUNTAIN) is None
    assert copy_limit(RATS) is None
    assert copy_limit(DWARVES) == 7


def test_create_list_update_delete(conn):
    deck = service.create(conn, "deck", "Burn", format="modern")
    service.create(conn, "cube", "My Cube")
    assert [c["name"] for c in service.list_collections(conn, "deck")] == ["Burn"]
    updated = service.update(conn, deck["id"], name="Boros Burn", description="fast")
    assert updated["name"] == "Boros Burn"
    service.delete(conn, deck["id"])
    with pytest.raises(service.NotFound):
        service.get(conn, deck["id"])
    assert len(service.list_collections(conn)) == 1


def test_rejects_unknown_format_and_empty_name(conn):
    with pytest.raises(service.InvalidRequest):
        service.create(conn, "deck", "X", format="commander")
    with pytest.raises(service.InvalidRequest):
        service.create(conn, "deck", "   ")


def test_format_blocks_illegal_cards(conn):
    deck = service.create(conn, "deck", "Pauper", format="pauper")
    service.add_card(conn, deck["id"], name="Counterspell", quantity=4)
    with pytest.raises(service.CardNotAllowed, match="not legal in Pauper"):
        service.add_card(conn, deck["id"], name="Æther Vial")
    legacy = service.create(conn, "deck", "Legacy", format="legacy")
    with pytest.raises(service.CardNotAllowed, match="banned"):
        service.add_card(conn, legacy["id"], oracle_id="lotus")


def test_add_increments_and_edit_moves_and_removes(conn):
    deck = service.create(conn, "deck", "Burn", format="modern")
    service.add_card(conn, deck["id"], name="Lightning Bolt", quantity=2)
    service.add_card(conn, deck["id"], name="Lightning Bolt", quantity=2)
    d = service.detail(conn, deck["id"])
    assert d["counts"]["main"] == 4
    service.set_card(conn, deck["id"], "bolt", "main", quantity=3, new_board="side")
    d = service.detail(conn, deck["id"])
    assert d["counts"] == {"main": 0, "side": 3, "maybe": 0}
    service.remove_card(conn, deck["id"], "bolt", "side")
    assert service.detail(conn, deck["id"])["cards"] == []


def test_cube_has_no_sideboard(conn):
    cube = service.create(conn, "cube", "Cube")
    with pytest.raises(service.InvalidRequest, match="no 'side' board"):
        service.add_card(conn, cube["id"], name="Lightning Bolt", board="side")


def test_validation(conn):
    deck = service.create(conn, "deck", "Vintage", format="vintage")
    service.add_card(conn, deck["id"], name="Lightning Bolt", quantity=3)
    service.add_card(conn, deck["id"], name="Lightning Bolt", quantity=2, board="side")
    service.add_card(conn, deck["id"], name="Black Lotus", quantity=2)
    service.add_card(conn, deck["id"], name="Mountain", quantity=30)
    service.add_card(conn, deck["id"], name="Counterspell", quantity=9, board="maybe")
    messages = [i["message"] for i in service.detail(conn, deck["id"])["issues"]]
    assert "Lightning Bolt: 5 copies (main + sideboard), max 4" in messages
    assert "Black Lotus: restricted in Vintage, max 1 copy" in messages
    assert "Main deck has 35 cards, needs at least 60" in messages
    assert not any("Counterspell" in m for m in messages)  # maybeboard is ignored
    assert not any("Mountain" in m for m in messages)  # basics are unlimited


def test_changing_format_flags_but_keeps_cards(conn):
    deck = service.create(conn, "deck", "Deck")
    service.add_card(conn, deck["id"], name="Æther Vial")
    service.update(conn, deck["id"], format="pauper")
    d = service.detail(conn, deck["id"])
    assert len(d["cards"]) == 1
    assert any(i["level"] == "error" and "Vial" in i["message"] for i in d["issues"])


def test_cube_singleton_warning(conn):
    cube = service.create(conn, "cube", "Cube")
    service.add_card(conn, cube["id"], name="Lightning Bolt", quantity=2)
    issues = service.detail(conn, cube["id"])["issues"]
    assert issues == [
        {
            "level": "warning",
            "message": "Lightning Bolt: 2 copies in a singleton cube",
            "oracle_id": "bolt",
        }
    ]


def test_import_report(conn):
    deck = service.create(conn, "deck", "Pauper", format="pauper")
    text = (
        "4 Lightning Bolt (2X2) 117\n4 Delver of Secrets\n2 Lightening Bolt\n"
        "1 Æther Vial\n0 Bad\n\n2 Counterspell\n"
    )
    report = service.import_text(conn, deck["id"], text)
    assert report.added == 10
    assert report.unresolved == [
        {"line": 3, "name": "Lightening Bolt", "suggestions": ["Lightning Bolt"]}
    ]
    assert report.rejected[0]["name"] == "Æther Vial"
    assert report.unparsed == [{"line": 5, "text": "0 Bad"}]
    d = service.detail(conn, deck["id"])
    assert d["counts"] == {"main": 8, "side": 2, "maybe": 0}


def test_import_replace_and_export_roundtrip(conn):
    deck = service.create(conn, "deck", "Burn", format="modern")
    service.import_text(conn, deck["id"], "4 Lightning Bolt\n20 Mountain\nSideboard\n2 Fire // Ice")
    text = service.export_text(conn, deck["id"])
    assert text == "4 Lightning Bolt\n20 Mountain\n\nSideboard\n2 Fire // Ice\n"

    copy = service.create(conn, "deck", "Copy", format="modern")
    service.import_text(conn, copy["id"], "1 Relentless Rats")
    service.import_text(conn, copy["id"], text, replace=True)
    assert service.export_text(conn, copy["id"]) == text


def test_active_collection(conn):
    a = service.create(conn, "deck", "A", under_construction=True)
    assert service.get_active_id(conn) == a["id"]
    b = service.create(conn, "deck", "B")
    service.update(conn, b["id"], under_construction=True)  # starting work switches active
    assert service.get_active_id(conn) == b["id"]
    assert service.get(conn, a["id"])["under_construction"]  # A keeps its flag
    service.set_active(conn, a["id"])
    assert service.get_active_id(conn) == a["id"]
    service.update(conn, a["id"], under_construction=False)  # finishing clears active
    assert service.get_active_id(conn) is None
    service.set_active(conn, b["id"])
    service.delete(conn, b["id"])
    assert service.get_active_id(conn) is None
