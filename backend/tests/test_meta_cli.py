import httpx
import pytest
import respx

from rhysticdb import db
from rhysticdb.cards.repo import import_cards
from rhysticdb.cards.tags import import_tags
from rhysticdb.config import settings
from rhysticdb.decks import service
from rhysticdb.meta.__main__ import main
from rhysticdb.meta.importer import import_tournament
from rhysticdb.meta.schema import init_meta

from .fake_cards import ALL, TAGS
from .topdeck_fixtures import tournament

BURN = {"Lightning Bolt": 4, "Fire // Ice": 2, "Relentless Rats": 4, "Mountain": 20}
TEMPO = {"Delver of Secrets": 4, "Counterspell": 4, "Æther Vial": 4, "Mountain": 18}


def event(i: int) -> dict:
    lists = [BURN, TEMPO] * 6
    return {
        "TID": f"legacy-{i}",
        "tournamentName": f"Legacy weekly {i}",
        "startDate": 1796000000 + i * 86400,
        "format": "Legacy",
        "standings": [
            {
                "id": f"e{i}p{n}",
                "name": f"P{n}",
                "wins": 2,
                "losses": 1,
                "deckObj": {"Mainboard": {k: {"count": v} for k, v in deck.items()}},
            }
            for n, deck in enumerate(lists)
        ],  # fmt: skip
        "rounds": [],
    }


@pytest.fixture
def filled_db():
    conn = db.connect(settings.db_path)
    db.init_db(conn)
    init_meta(conn)
    import_cards(conn, ALL)
    import_tags(conn, TAGS)
    for i in range(5):
        import_tournament(conn, event(i))
    yield conn
    conn.close()


def test_status(filled_db, capsys):
    assert main(["status"]) == 0
    out = capsys.readouterr().out
    assert "legacy" in out and "60" in out


def test_suggest(filled_db, capsys):
    deck = service.create(filled_db, "deck", "My burn", format="legacy")
    service.import_text(filled_db, deck["id"], "4 Lightning Bolt\n20 Mountain")
    assert main(["suggest", "--collection", str(deck["id"])]) == 0
    out = capsys.readouterr().out
    suggestions = out.split("Suggested cards:")[1].split("Per 60 cards")[0]
    first = suggestions.strip().splitlines()[0]
    assert "Fire // Ice" in first or "Relentless Rats" in first
    names = [line.split("  in ")[0] for line in suggestions.strip().splitlines()]
    assert not any("Mountain" in n for n in names)  # basic lands are never suggested
    assert not any("Counterspell" in n for n in names)  # no positive evidence: not listed
    assert "most similar lists" in out


def test_suggest_needs_data(capsys):
    conn = db.connect(settings.db_path)
    db.init_db(conn)
    deck = service.create(conn, "deck", "x", format="modern")
    conn.close()
    assert main(["suggest", "--collection", str(deck["id"])]) == 1
    assert "decklists imported" in capsys.readouterr().out


def test_evaluate_needs_enough_decks(filled_db, capsys):
    assert main(["evaluate", "--format", "legacy", "--hide", "1"]) == 0  # 60 decks
    assert "cooccurrence" in capsys.readouterr().out


def test_archetypes(filled_db, capsys):
    assert main(["archetypes", "--format", "legacy", "--min-cluster-size", "5"]) == 0
    out = capsys.readouterr().out
    assert "2 archetypes" in out and "0.0% left as other" in out
    assert "Mono-Red: Lightning Bolt" in out
    assert main(["archetypes", "--format", "modern"]) == 1  # no modern decks
    assert "No archetypes found" in capsys.readouterr().out


@respx.mock
def test_import_topdeck(monkeypatch, capsys):
    monkeypatch.setenv("RHYSTICDB_TOPDECK_API_KEY", "k")
    conn = db.connect(settings.db_path)
    db.init_db(conn)
    import_cards(conn, ALL)
    conn.close()
    respx.post("https://topdeck.gg/api/v2/tournaments").mock(
        return_value=httpx.Response(200, json=[tournament(), tournament(fmt="EDH", tid="e")])
    )
    assert main(["import-topdeck", "--format", "modern", "--days", "7"]) == 0
    out = capsys.readouterr().out
    assert "Imported 1 events, 4 entries (3 with decklists), 4 matches" in out
    assert "Not A Real Card (1)" in out and "Data provided by TopDeck.gg" in out


def test_import_without_key(monkeypatch, capsys):
    monkeypatch.delenv("RHYSTICDB_TOPDECK_API_KEY", raising=False)
    monkeypatch.chdir(settings.db_path.parent.parent)  # no .env here
    assert main(["import-topdeck"]) == 1
    assert "RHYSTICDB_TOPDECK_API_KEY" in capsys.readouterr().out
