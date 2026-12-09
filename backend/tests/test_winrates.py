import pytest

from rhysticdb.analysis import archetypes as arch
from rhysticdb.analysis import winrates as wr
from rhysticdb.analysis.model import ModelCache
from rhysticdb.analysis.winrates import Match, Record, WinRates

from .test_archetypes import SMALL, aconn  # noqa: F401  (fixture)


def matches(a: int, b: int, score_a: list[float], start: int = 0, month: str = "2025-01"):
    """Matches between archetypes a and b, one fresh pair of decks each."""
    return [Match(start + 2 * i, start + 2 * i + 1, a, b, s, month) for i, s in enumerate(score_a)]


def test_record_and_wilson():
    r = Record()
    for s in (1, 1, 0, 0.5):
        r.add(s)
    assert (r.wins, r.losses, r.draws, r.games, r.score, r.rate) == (2, 1, 1, 4, 2.5, 0.625)
    lo, hi = wr.wilson(0.5, 100)
    assert lo == pytest.approx(0.404, abs=0.001) and hi == pytest.approx(0.596, abs=0.001)
    assert wr.wilson(None, 0) is None


def test_bradley_terry_orders_and_shrinks():
    # A beats B 70%, B beats C 70%; A never met C
    ms = matches(1, 2, [1] * 70 + [0] * 30) + matches(2, 3, [1] * 70 + [0] * 30, start=1000)
    s = wr.bradley_terry(ms, prior_games=0.01)
    assert s[1] > s[2] > s[3]
    assert wr.p_beats(s, 1, 2) == pytest.approx(0.7, abs=0.01)
    assert wr.p_beats(s, 1, 3) > 0.8  # implied by the chain
    # A strong prior pulls a 3-0 record most of the way back to 50%
    tiny = wr.bradley_terry(matches(1, 2, [1, 1, 1]), prior_games=20)
    assert 0.5 < wr.p_beats(tiny, 1, 2) < 0.65  # raw would be 100%


def test_archetype_records_skip_mirrors_and_count_draws():
    ms = matches(1, 2, [1, 0.5, 0]) + matches(1, 1, [1, 1], start=100)
    w = WinRates.build(ms)
    a = w.archetype(1)
    assert (a["games"], a["wins"], a["draws"], a["losses"], a["win_rate"]) == (3, 1, 1, 1, 0.5)
    assert a["field_share"] == 0.5 and w.archetype(3) is None
    assert w.deck_records[100].wins == 1  # mirrors still count for the decks themselves


def test_matchup_pulls_raw_towards_prediction():
    ms = matches(1, 2, [1] * 60 + [0] * 40) + matches(1, 3, [1, 1], start=500)
    w = WinRates.build(ms)
    m12 = w.matchup(1, 2)
    assert m12["games"] == 100 and m12["raw"] == 0.6
    assert m12["win_rate"] == pytest.approx(0.6, abs=0.01)  # plenty of games: data wins
    m13 = w.matchup(1, 3)
    assert m13["raw"] == 1.0 and m13["win_rate"] < 0.9  # two games: pulled back
    assert m13["interval"][0] < m13["win_rate"] < m13["interval"][1]
    assert w.matchup(2, 1)["games"] == 100 and w.matchup(1, 1) is None


def test_card_effect_is_month_adjusted():
    # Archetype 1 is strong in January and weak in February against archetype 2.
    jan = matches(1, 2, [1] * 30 + [0] * 10, month="2025-01")
    feb = matches(1, 2, [1] * 10 + [0] * 30, start=1000, month="2025-02")
    w = WinRates.build(jan + feb)
    decks = {}
    for i, m in enumerate(jan + feb):
        cards = {"core": 4}
        if m.month == "2025-01":
            cards["old"] = 4  # played only in January: no real effect
        if m.score_a == 1 and i % 2 == 0:
            cards["good"] = 4  # played by half the winners, in both months
        decks[m.deck_a] = cards
        decks[m.deck_b] = {"other": 4}
    found = {c["oracle_id"]: c for c in w.cards(1, decks, min_games=5)}
    assert "core" not in found  # every deck plays it: nothing to compare
    assert found["old"]["with"] == 0.75 and found["old"]["without"] == 0.25
    assert found["old"]["difference"] == pytest.approx(0, abs=1e-9)  # the month explains it
    assert found["good"]["difference"] > 0.2 and found["good"]["interval"][0] > 0


def test_load_matches_and_model(aconn):  # noqa: F811
    arch.save(aconn, arch.build(aconn, "legacy", SMALL))
    assigned = arch.deck_archetypes(aconn, "legacy")
    by_arch: dict[int, list[int]] = {}
    for deck, a in sorted(assigned.items()):
        by_arch.setdefault(a, []).append(deck)
    (a, a_decks), (b, b_decks) = sorted(by_arch.items())
    event = aconn.execute("SELECT event_id FROM meta_decks WHERE id = ?", (a_decks[0],)).fetchone()
    rows = [(event[0], "1", 0, x, y, "a") for x, y in zip(a_decks[:20], b_decks[:20], strict=True)]
    rows += [(event[0], "Top 8", 1, a_decks[0], b_decks[0], "b")]  # playoffs don't count
    rows += [(event[0], "2", 0, a_decks[0], None, "a")]  # no opponent deck: doesn't count
    aconn.executemany(
        "INSERT INTO meta_matches (event_id, round, is_playoff, deck_a, deck_b, result) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        rows,
    )
    loaded = wr.load_matches(aconn, "legacy")
    assert len(loaded) == 20 and all(m.score_a == 1 for m in loaded)
    model = ModelCache().get(aconn, "legacy")
    assert model.winrates.archetype(a)["win_rate"] == 1.0
    closest = model.analyse(aconn, {"bolt": 4, "mountain": 20})["archetypes"]
    first = closest[0]
    assert first["win_rate"]["games"] == 20 and closest[1]["matchups"] is None
    assert first["matchups"]["best"] == []  # 20 games: below the default 30
    assert model.matchups(first["id"], min_games=10)["best"][0]["games"] == 20
