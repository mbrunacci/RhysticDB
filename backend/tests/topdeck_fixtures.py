"""A TopDeck.gg search result shaped like the API docs (Dec 2026), covering:
structured decks (two shapes), a text decklist with ~~headers~~, a URL-only decklist,
an unknown card name, a draw, a bye and a Top 8 round."""

TID = "modern-test-1"
ALICE, BOB = {"name": "Alice", "id": "p1"}, {"name": "Bob", "id": "p2"}


def tournament(fmt="Modern", tid=TID):
    return {
        "TID": tid,
        "tournamentName": "Test Modern 1K",
        "swissNum": 2,
        "startDate": 1796000000,
        "game": "Magic: The Gathering",
        "format": fmt,
        "topCut": 2,
        "standings": [
            {"id": "p1", "name": "Alice", "winsSwiss": 2, "lossesSwiss": 0, "wins": 3, "losses": 0,
             "draws": 0, "archetype": "Burn",
             "deckObj": {"Mainboard": {"Lightning Bolt": {"count": 4, "id": "x"},
                                       "Mountain": {"count": 20}},
                         "Sideboard": {"Relentless Rats": {"count": 2}}}},
            {"id": "p2", "name": "Bob", "wins": 1, "losses": 1, "draws": 0,
             "decklist": "~~Mainboard~~\n4 Delver of Secrets\n4 Counterspell\n2 Fire // Ice\n"
                         "~~Sideboard~~\n1 Not A Real Card"},
            {"id": "p3", "name": "Cara", "wins": 0, "losses": 1, "draws": 1,
             "decklist": "https://moxfield.com/decks/abc"},
            {"id": "p4", "name": "Dan", "wins": 0, "losses": 1, "draws": 1},
        ],
        "rounds": [
            {"round": 1, "tables": [
                {"table": 1, "players": [ALICE, BOB],
                 "winner": "Alice", "winner_id": "p1", "winner_games": 2, "loser_games": 1,
                 "status": "Completed"},
                {"table": 2, "players": [{"name": "Cara", "id": "p3"}, {"name": "Dan", "id": "p4",
                 "deckObj": {"Mainboard": [{"name": "Seven Dwarves", "count": 7}],
                             "Tokens": {"Goblin": 1}}}],
                 "winner": "Draw", "winner_id": "Draw", "winner_games": None, "loser_games": None,
                 "status": "Completed"},
            ]},
            {"round": 2, "tables": [
                {"table": 1, "players": [{"name": "Bob", "id": "p2"}, {"name": "Dan", "id": "p4"}],
                 "winner": "Bob", "winner_id": "p2", "winner_games": 2, "loser_games": 0,
                 "status": "Completed"},
                {"table": "Byes", "players": [{"name": "Cara", "id": "p3"}], "status": "Bye"},
            ]},
            {"round": "Top 2", "tables": [
                {"table": 1, "players": [BOB, ALICE],
                 "winner": "Alice", "winner_id": "p1", "winner_games": 2, "loser_games": 0,
                 "status": "Completed"},
            ]},
        ],
    }  # fmt: skip
