import json

import pytest

from rhysticdb.meta.importer import (
    ImportStats,
    cards_from_deckobj,
    cards_from_text,
    import_tournament,
    load_decks,
    summary,
)
from rhysticdb.meta.schema import init_meta

from .topdeck_fixtures import TID, tournament


@pytest.fixture
def mconn(conn):
    init_meta(conn)
    return conn


def test_deckobj_shapes_and_unknown_sections():
    stats = ImportStats()
    obj = {"Mainboard": {"A": {"count": 4}, "B": 2}, "Sideboard": [{"name": "C", "count": 1}],
           "Tokens": {"T": 1}, "Commanders": {},
           "metadata": {"game": "Magic: The Gathering", "format": "Modern",
                        "importedFrom": "https://moxfield.com/decks/x"}}  # fmt: skip
    assert cards_from_deckobj(obj, stats) == [("A", 4, "main"), ("B", 2, "main"), ("C", 1, "side")]
    assert stats.unknown_sections == {"Tokens": 1}


def test_text_decklists():
    assert cards_from_text("~~Mainboard~~\n4 A\n~~Sideboard~~\n1 B") == [
        ("A", 4, "main"),
        ("B", 1, "side"),
    ]
    assert cards_from_text("https://moxfield.com/decks/x") == []
    assert cards_from_text("4 A\n\n2 B") == [("A", 4, "main"), ("B", 2, "side")]


def test_import_tournament(mconn):
    stats = import_tournament(mconn, tournament())
    assert (stats.events, stats.decks, stats.decks_with_lists, stats.matches) == (1, 4, 3, 4)
    assert stats.unresolved == {"Not A Real Card": 1}
    assert stats.no_list == {"only a link to a decklist site": 1}  # Cara

    event = mconn.execute("SELECT * FROM meta_events").fetchone()
    assert event["format"] == "modern" and event["source_id"] == TID and event["players"] == 4
    decks = {r["player_name"]: dict(r) for r in mconn.execute("SELECT * FROM meta_decks")}
    assert decks["Alice"]["standing"] == 1 and decks["Alice"]["wins"] == 2  # Swiss record
    assert decks["Alice"]["archetype"] == "Burn"
    assert decks["Cara"]["has_list"] == 0  # URL only
    assert decks["Dan"]["has_list"] == 1  # list found in the rounds
    assert json.loads(decks["Bob"]["unresolved"]) == ["Not A Real Card"]

    bob = {(r["oracle_id"], r["board"]): r["quantity"] for r in mconn.execute(
        "SELECT * FROM meta_deck_cards WHERE deck_id = ?", (decks["Bob"]["id"],))}  # fmt: skip
    assert bob == {("delver", "main"): 4, ("cspell", "main"): 4, ("fireice", "main"): 2}

    matches = [dict(r) for r in mconn.execute("SELECT * FROM meta_matches ORDER BY id")]
    assert [(m["round"], m["result"], m["is_playoff"]) for m in matches] == [
        ("1", "a", 0), ("1", "draw", 0), ("2", "a", 0), ("Top 2", "b", 1),
    ]  # fmt: skip
    assert (matches[0]["games_a"], matches[0]["games_b"]) == (2, 1)
    assert (matches[3]["games_a"], matches[3]["games_b"]) == (0, 2)  # loser listed first


def test_reimport_replaces_and_other_formats_are_skipped(mconn):
    import_tournament(mconn, tournament())
    import_tournament(mconn, tournament())
    assert mconn.execute("SELECT COUNT(*) FROM meta_events").fetchone()[0] == 1
    assert mconn.execute("SELECT COUNT(*) FROM meta_matches").fetchone()[0] == 4
    skipped = import_tournament(mconn, tournament(fmt="EDH", tid="edh-1"))
    assert skipped.skipped_events == 1 and skipped.events == 0


def test_load_decks_and_summary(mconn):
    import_tournament(mconn, tournament())
    decks = load_decks(mconn, "modern")
    assert sorted(len(d) for d in decks.values()) == [1, 2, 3]
    assert load_decks(mconn, "modern", boards=("main", "side"))  # sideboards included on request
    assert load_decks(mconn, "pauper") == {}
    (row,) = summary(mconn)
    assert (row["format"], row["events"], row["entries"], row["lists"], row["matches"]) == (
        "modern", 1, 4, 3, 4,
    )  # fmt: skip
