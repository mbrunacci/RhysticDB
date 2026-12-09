import json

from rhysticdb.meta.decklistcache import format_of, import_file, iter_files, to_tournament
from rhysticdb.meta.importer import load_decks
from rhysticdb.meta.schema import init_meta


def match(a, b, result):
    return {"Player1": a, "Player2": b, "Result": result}


ITEM = {
    "Tournament": {"Date": "2025-03-16T09:00:00Z", "Name": "Test Open (Modern)",
                   "Uri": "https://melee.gg/Tournament/View/1"},
    "Decks": [
        {"Player": "Ann", "Result": "1st Place",
         "Mainboard": [{"Count": 4, "CardName": "Lightning Bolt"},
                       {"Count": 20, "CardName": "Mountain"}],
         "Sideboard": [{"Count": 2, "CardName": "Relentless Rats"}]},
        {"Player": "Ben", "Result": "2nd Place",
         "Mainboard": [{"Count": 4, "CardName": "Delver of Secrets && Insectile Aberration"},
                       {"Count": 4, "CardName": "Counterspell"}],
         "Sideboard": []},
        {"Player": "Cy", "Result": "5-0",
         "Mainboard": [{"Count": 2, "CardName": "Fire // Ice"}], "Sideboard": []},
    ],
    "Standings": [
        {"Rank": 2, "Player": "Ben", "Wins": 2, "Losses": 1, "Draws": 0},
        {"Rank": 1, "Player": "Ann", "Wins": 3, "Losses": 0, "Draws": 0},
    ],
    "Rounds": [
        {"RoundName": "Round 1", "Matches": [
            {"Player1": "Ann", "Player2": "Ben", "Result": "2-1-0"},
            {"Player1": "Cy", "Player2": "-", "Result": "bye"}]},
        {"RoundName": "Round 2", "Matches": [match("Ben", "Ann", "1-1-1")]},
        {"RoundName": "Finals", "Matches": [match("Ben", "Ann", "0-2-0")]},
    ],
}  # fmt: skip


def test_format_detection(tmp_path):
    assert format_of(tmp_path / "modern-challenge-32-2025-06-0912792715.json") == "modern"
    assert format_of(tmp_path / "premodern-league-2025-01-01.json") == "premodern"
    assert format_of(tmp_path / "liga-46-269150.json", "Weekly (Pauper)") == "pauper"
    assert format_of(tmp_path / "vintage-cube-draft.json") == "vintage"
    assert format_of(tmp_path / "commander-night.json") is None


def test_to_tournament():
    t = to_tournament(ITEM, "melee.gg/x.json", "modern")
    assert [s["name"] for s in t["standings"]] == ["Ann", "Ben", "Cy"]  # by rank, then the rest
    assert t["standings"][2]["standing"] is None
    assert t["startDate"] == "2025-03-16"
    r1, r2, final = t["rounds"]
    assert r1["round"] == "1" and len(r1["tables"]) == 1  # bye skipped
    assert r1["tables"][0]["winner_id"] == "Ann"
    assert r1["tables"][0]["winner_games"] == 2 and r1["tables"][0]["loser_games"] == 1
    assert r2["tables"][0]["winner_id"] == "Draw"
    assert final["round"] == "Finals" and final["tables"][0]["winner_id"] == "Ann"


def test_import_files(conn, tmp_path):
    init_meta(conn)
    root = tmp_path / "MTGODecklistCache"
    path = root / "Tournaments" / "melee.gg" / "2025" / "03" / "16" / "test-open-modern-1.json"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(ITEM), encoding="utf-8")
    old = root / "Tournaments" / "melee.gg" / "2023" / "01" / "01" / "old-modern-2.json"
    old.parent.mkdir(parents=True)
    old.write_text(json.dumps(ITEM), encoding="utf-8")
    other = root / "Tournaments" / "melee.gg" / "2025" / "03" / "16" / "pauper-3.json"
    other.write_text(json.dumps(ITEM), encoding="utf-8")

    files = list(iter_files(root, "modern", since="2024-07-01"))
    assert files == [path]
    stats = import_file(conn, path, root, "modern")
    assert (stats.events, stats.decks_with_lists, stats.matches) == (1, 3, 3)
    assert not stats.unresolved  # "&&" double-faced names are understood
    decks = load_decks(conn, "modern")
    assert sorted(len(d) for d in decks.values()) == [1, 2, 2]
    standings = dict(conn.execute("SELECT player_name, standing FROM meta_decks").fetchall())
    assert standings == {"Ann": 1, "Ben": 2, "Cy": None}
    playoff = conn.execute("SELECT is_playoff FROM meta_matches WHERE round = 'Finals'").fetchone()
    assert playoff[0] == 1
    import_file(conn, path, root, "modern")  # same file again replaces it
    assert conn.execute("SELECT COUNT(*) FROM meta_events").fetchone()[0] == 1
