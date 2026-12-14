import pytest

from rhysticdb import db
from rhysticdb.cards.tags import (
    DEFAULT_HIDDEN,
    card_tags,
    collection_breakdown,
    import_tags,
    set_visibility,
    status,
    visibility_overview,
)
from rhysticdb.decks import service
from rhysticdb.decks.stats import deck_stats, pips

from .fake_cards import CYCLE, TAGS


@pytest.fixture
def deck(conn):
    d = service.create(conn, "deck", "Test")
    service.import_text(
        conn, d["id"], "4 Lightning Bolt\n2 Counterspell\n20 Mountain\n\n3 Relentless Rats"
    )
    return d["id"]


def by_label(result):
    return {t["label"]: t for t in result["tags"]}


def test_import_status_and_card_tags(conn):
    assert status(conn) == {
        "count": 18,
        "hidden": 6,
        "source_updated_at": "2026-12-08T10:00:32+00:00",
    }
    labels = [t["label"] for t in card_tags(conn, "bolt")]
    assert labels == ["burn any", "spot removal"]  # very_strong first, non-functional hidden
    with_hidden = {t["label"] for t in card_tags(conn, "bolt", include_hidden=True)}
    assert {"meme", "cycle-lea-boon", "alliteration"} <= with_hidden
    cspell = {t["label"]: t for t in card_tags(conn, "cspell")}
    assert cspell["counterspell"]["annotation"] == "Hard counter"


def test_child_with_one_visible_parent_stays_visible(conn):
    # cycle-checkland is under "cycle" (hidden) and "dual land" (visible)
    assert [t["label"] for t in card_tags(conn, "fireice")] == ["cycle-checkland"]


def test_unhide_a_family_and_reset(conn):
    set_visibility(conn, CYCLE, False)
    assert "cycle-lea-boon" in [t["label"] for t in card_tags(conn, "bolt")]  # inherited
    set_visibility(conn, "t-boon", True)  # but this one child stays hidden on request
    assert "cycle-lea-boon" not in [t["label"] for t in card_tags(conn, "bolt")]
    set_visibility(conn, CYCLE, None)
    set_visibility(conn, "t-boon", None)
    assert status(conn)["hidden"] == 6


def test_self_only_defaults_keep_their_children(conn):
    assert [t["label"] for t in card_tags(conn, "delver")] == [
        "cantrip"
    ]  # triggered ability hidden
    assert "cast trigger-other" in [t["label"] for t in card_tags(conn, "cspell")]
    set_visibility(conn, "4d7fc833-e0af-4022-b298-6a9c99a56ac1", True)  # your choice: whole family
    assert "cast trigger-other" not in [t["label"] for t in card_tags(conn, "cspell")]


def test_hide_a_functional_tag_survives_reimport(conn, deck):
    info = set_visibility(conn, "t-burn", True)
    assert info["hidden"] and info["reason"] == "you hid it"
    import_tags(conn, TAGS)  # daily refresh: choices are keyed by id and kept
    assert "burn any" not in by_label(collection_breakdown(conn, deck))
    overview = {t["label"]: t for t in visibility_overview(conn)}
    assert overview["burn any"]["choice"] == "hidden"
    assert overview["cycle"]["default_hidden"] and overview["cycle"]["hides"] == 2


def test_hidden_child_does_not_feed_parents(conn, deck):
    set_visibility(conn, "t-spot", True)
    tags = by_label(collection_breakdown(conn, deck))
    assert "removal" not in tags  # only reached bolt through spot removal
    assert [c["name"] for c in tags["interaction"]["cards"]] == ["Counterspell"]


def test_unknown_tag_id(conn):
    with pytest.raises(KeyError):
        set_visibility(conn, "nope", True)


def test_default_list_is_ids_only():
    assert all(len(k) == 36 and k.count("-") == 4 for k in DEFAULT_HIDDEN)


def test_upgrade_from_v2_database(tmp_path):
    path = tmp_path / "old.sqlite"
    old = db.connect(path)
    old.executescript("""
        CREATE TABLE tags (id TEXT PRIMARY KEY, label TEXT NOT NULL, description TEXT NOT NULL
            DEFAULT '', uri TEXT, parent_ids TEXT NOT NULL DEFAULT '[]',
            noise INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE card_tags (oracle_id TEXT NOT NULL, tag_id TEXT NOT NULL, weight TEXT,
            PRIMARY KEY (oracle_id, tag_id));
        PRAGMA user_version = 2;
    """)
    old.execute("INSERT INTO tags (id, label) VALUES (?, 'cycle')", (CYCLE,))
    old.execute("INSERT INTO tags (id, label) VALUES ('x', 'ramp')")
    old.commit()
    db.init_db(old)
    assert old.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    assert dict(old.execute("SELECT label, hidden FROM tags").fetchall()) == {"cycle": 1, "ramp": 0}
    old.execute("INSERT INTO card_tags (oracle_id, tag_id, annotation) VALUES ('a', 'x', 'note')")
    old.close()


def test_upgrade_from_v3_adds_card_columns(tmp_path):
    old = db.connect(tmp_path / "v3.sqlite")
    old.executescript("""
        CREATE TABLE cards (oracle_id TEXT PRIMARY KEY, name TEXT NOT NULL, layout TEXT,
            mana_cost TEXT, cmc REAL, type_line TEXT, oracle_text TEXT, colors TEXT,
            color_identity TEXT, keywords TEXT, legalities TEXT, image_normal TEXT,
            image_small TEXT, scryfall_uri TEXT, artist TEXT, set_name TEXT, rarity TEXT);
        PRAGMA user_version = 3;
    """)
    db.init_db(old)
    cols = [r[1] for r in old.execute("PRAGMA table_info(cards)")]
    # added last, in schema order, so positional inserts line up
    assert cols[-2:] == ["produced_mana", "image_back"]
    assert old.execute("PRAGMA user_version").fetchone()[0] == db.SCHEMA_VERSION
    old.close()


def test_breakdown_rolls_up_into_parents(conn, deck):
    tags = by_label(collection_breakdown(conn, deck))
    assert tags["spot removal"]["copies"] == 4 and tags["spot removal"]["direct"]
    assert tags["removal"]["copies"] == 4 and not tags["removal"]["direct"]
    # bolt reaches "interaction" via spot removal, counterspell directly via counterspell
    assert tags["interaction"]["copies"] == 6
    assert [c["name"] for c in tags["interaction"]["cards"]] == ["Lightning Bolt", "Counterspell"]
    assert "meme" not in tags and "cycle-lea-boon" not in tags and "alliteration" not in tags
    assert list(tags)[0] == "interaction"  # most copies first


def test_breakdown_without_rollup_and_with_sideboard(conn, deck):
    result = collection_breakdown(conn, deck, rollup=False)
    assert set(by_label(result)) == {
        "spot removal",
        "burn any",
        "counterspell",
        "cast trigger-other",
    }
    assert [c["name"] for c in result["untagged"]] == ["Mountain"]
    assert result["total_copies"] == 26

    with_side = collection_breakdown(conn, deck, boards=["main", "side"])
    loops = by_label(with_side)
    assert loops["loop a"]["copies"] == 3 and loops["loop b"]["copies"] == 3  # cycle is safe
    assert with_side["total_copies"] == 29


def test_breakdown_can_include_hidden(conn, deck):
    tags = by_label(collection_breakdown(conn, deck, include_hidden=True))
    assert tags["meme"]["copies"] == 4 and tags["meme"]["hidden"]
    assert tags["card names"]["copies"] == 4  # rolled up from alliteration


def test_strong_taggings_are_marked(conn, deck):
    tags = by_label(collection_breakdown(conn, deck))
    assert tags["burn any"]["cards"][0]["strong"] is True
    assert tags["spot removal"]["cards"][0]["strong"] is False


def test_pips():
    assert pips("{2}{W/U}{B/P}{X}{C}{G}{G}") == {"W": 1, "U": 1, "B": 1, "C": 1, "G": 2}


def test_deck_stats(conn, deck):
    service.add_card(conn, deck, name="Fire // Ice", quantity=1)  # MV 4
    service.add_card(conn, deck, name="Seven Dwarves", quantity=2)  # creature, MV 2
    stats = service.detail(conn, deck)["stats"]
    curve = {b["mv"]: (b["creature"], b["other"]) for b in stats["curve"]}
    assert curve["1"] == (0, 4) and curve["2"] == (2, 2) and curve["4"] == (0, 1)
    assert stats["lands"] == 20 and stats["nonlands"] == 9
    assert stats["average_mv"] == round((4 * 1 + 2 * 2 + 2 * 2 + 4) / 9, 2)
    assert stats["pips"] == {"R": 4, "U": 4}  # sideboard rats are not counted


def test_seven_plus_bucket():
    rows = [{"board": "main", "quantity": 1, "cmc": 9, "type_line": "Creature", "mana_cost": "{9}"}]
    assert deck_stats(rows)["curve"][-1] == {"mv": "7+", "creature": 1, "other": 0}


def test_duplicate(conn, deck):
    service.update(conn, deck, format="legacy", under_construction=True)
    copy = service.duplicate(conn, deck)
    assert copy["name"] == "Test (copy)" and copy["format"] == "legacy"
    assert not copy["under_construction"] and service.get_active_id(conn) == deck
    assert service.export_text(conn, copy["id"]) == service.export_text(conn, deck)
    service.remove_card(conn, copy["id"], "bolt", "main")  # independent of the original
    assert service.detail(conn, deck)["counts"]["main"] == 26
    named = service.duplicate(conn, deck, name="  Burn v2 ")
    assert named["name"] == "Burn v2"
    with pytest.raises(service.NotFound):
        service.duplicate(conn, 999)
