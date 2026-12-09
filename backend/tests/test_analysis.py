import math
import random

import pytest

from rhysticdb.analysis.benchmark import gap_report
from rhysticdb.analysis.cooccurrence import CoOccurrence
from rhysticdb.analysis.evaluate import hide_cards_test
from rhysticdb.analysis.features import CardFeatures, profile, vector


def synthetic_decks(n=300, seed=1):
    """Three archetypes with their own cores, plus shared staples and lands."""
    rng = random.Random(seed)
    cores = {a: [f"{a}{i}" for i in range(12)] for a in "abc"}
    staples = ["s1", "s2", "s3", "s4"]
    decks = {}
    for i in range(n):
        core = cores["abc"[i % 3]]
        cards = rng.sample(core, 9) + rng.sample(staples, 2)
        decks[i] = {c: 4 for c in cards} | {"land1": 10, "land2": 10}
    return decks


def test_npmi_by_hand():
    model = CoOccurrence([{"x", "y"}, {"x", "y"}, {"x", "z"}, {"w"}])
    expected = math.log(0.5 / (0.75 * 0.5)) / -math.log(0.5)
    assert model.npmi("x", "y") == pytest.approx(expected)
    assert model.npmi("x", "z") is None  # seen together only once: unknown
    assert CoOccurrence([{"x", "y"}] * 3).npmi("x", "y") == 1.0


def test_recommend_finds_archetype_partners():
    decks = synthetic_decks()
    model = CoOccurrence(d.keys() for d in decks.values())
    suggestions = model.recommend(["a0", "a1", "a2", "land1"], top=8)
    names = [s.oracle_id for s in suggestions]
    assert all(n.startswith("a") for n in names[:5])
    assert suggestions[0].because and suggestions[0].decks > 0
    assert not any(n.startswith(("b", "c")) for n in names)
    only_staples = model.recommend(["a0"], top=50, allow=lambda c: c.startswith("s"))
    assert {s.oracle_id for s in only_staples} <= {"s1", "s2", "s3", "s4"}


def test_deck_synergy_prefers_coherent_decks():
    model = CoOccurrence(d.keys() for d in synthetic_decks().values())
    coherent = model.deck_synergy(["a0", "a1", "a2", "a3"])
    mixed = model.deck_synergy(["a0", "b1", "c2", "s1"])
    assert coherent["synergy"] > 0.2 and coherent["coverage"] == 1.0
    assert mixed["synergy"] is None or mixed["synergy"] < coherent["synergy"]


def test_hide_cards_test_beats_popularity():
    result = hide_cards_test(synthetic_decks(), is_land=lambda c: c.startswith("land"), hide=3)
    assert result["test_decks"] == 60 and result["train_decks"] == 240
    co, pop = result["cooccurrence"], result["popularity"]
    assert co["recall@10"] > pop["recall@10"] and co["mrr"] > pop["mrr"]
    assert 0 <= co["recall@10"] <= 1


# Features and benchmarks use the fake card database (conftest `conn`).


def test_profile_with_tags(conn):
    feats = CardFeatures(conn, ["bolt", "mountain", "delver", "cspell"])
    p = profile({"bolt": 4, "mountain": 20, "delver": 4, "cspell": 4}, feats)
    assert (p.total, p.lands, p.nonlands) == (32, 20, 12)
    assert p.curve[1] == 8 and p.curve[2] == 4
    assert p.average_mv == pytest.approx((4 + 4 + 8) / 12)
    labels = {feats.tag_labels[t]: n for t, n in p.tag_counts.items()}
    assert labels["spot removal"] == 4 and labels["removal"] == 4  # rolled up
    assert labels["interaction"] == 8  # bolt via spot removal + counterspell
    assert "meme" not in labels and "triggered ability" not in labels  # hidden tags
    assert len(vector(p, sorted(p.tag_counts))) == 8 + 2 + len(p.tag_counts)


def find(rows, label):
    """A row by label, also when it was merged into a row with identical numbers."""
    return next(r for r in rows if r["label"] == label or label in r["same_as"])


def test_gap_report(conn):
    ids = ["bolt", "mountain", "fireice", "delver", "cspell"]
    feats = CardFeatures(conn, ids)
    burn = {i: {"bolt": 4, "fireice": 2, "mountain": 24} for i in range(20)}  # 30 cards
    burn[99] = {"bolt": 4, "fireice": 2, "mountain": 22}  # one different list
    tempo = {100 + i: {"delver": 4, "cspell": 4, "mountain": 18} for i in range(20)}
    mine = {"fireice": 4, "mountain": 26}  # a burn-ish deck without Lightning Bolt
    report = gap_report(mine, burn | tempo, feats, k=2)
    near = report["neighbours"]
    assert [n["copies"] for n in near] == [20, 1]  # identical lists counted once
    assert all(i < 100 for n in near for i in n["deck_ids"])  # compared with burn decks
    spot = find(report["rows"], "spot removal")
    assert spot["you"] == 0 and spot["typical"] == pytest.approx(8.3, abs=0.1)  # per 60 cards
    assert spot["outside"] > 0
    assert find(report["rows"], "burn any") is spot  # same numbers: one merged row
    assert report["per"] == 60


def test_gap_report_scales_half_decks(conn):
    feats = CardFeatures(conn, ["bolt", "mountain"])
    full = {i: {"bolt": 4, "mountain": 56} for i in range(5)}
    half = {"bolt": 2, "mountain": 28}  # same proportions, half the size
    spot = find(gap_report(half, full, feats, k=5)["rows"], "spot removal")
    assert spot["you"] == spot["typical"] == 4.0
    assert spot["outside"] == 0
