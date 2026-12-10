import math

import numpy as np
import pytest

from rhysticdb.analysis.cooccurrence import CoOccurrence
from rhysticdb.analysis.embeddings import CardSpace, card_text, scale, text_features
from rhysticdb.analysis.evaluate import hide_cards_test
from rhysticdb.analysis.model import FormatModel, _core_share

from .test_analysis import synthetic_decks


def card(name, type_line, text, keywords=()):
    return {"name": name, "type_line": type_line, "oracle_text": text, "keywords": list(keywords)}


CARDS = {
    "cat1": card("Pride Lord", "Creature — Cat", "Other Cats you control get +1/+1."),
    "cat2": card("Pouncer", "Creature — Cat", "Whenever another Cat enters, put a +1/+1 counter."),
    "cat3": card("Caracal", "Creature — Cat", "When Caracal enters, create two 1/1 Cat tokens."),
    "cat4": card("Leonin", "Creature — Cat Soldier", "Cats you control have lifelink."),
    "gob1": card("Gob Chief", "Creature — Goblin", "Other Goblins you control get +1/+1."),
    "gob2": card("Gob Mob", "Creature — Goblin", "Create a 1/1 red Goblin token."),
    "gob3": card("Gob Boss", "Creature — Goblin", "Goblins you control have haste."),
    "bolt": card("Bolt", "Instant", "Bolt deals 3 damage to any target."),
    "shock": card("Shock", "Instant", "Shock deals 2 damage to any target."),
    "burn": card("Burn", "Sorcery", "Burn deals 4 damage to any target."),
    "land": card("Plains", "Basic Land — Plains", "({T}: Add {W}.)"),
}
TAGS = {"cat1": {"anthem"}, "gob1": {"anthem"}, "cat2": {"counters"}, "bolt": {"burn"},
        "shock": {"burn"}, "burn": {"burn"}}  # fmt: skip
LABELS = {"anthem": "power boost to all", "counters": "gains pp counters", "burn": "burn"}


def is_land(c):
    return c == "land"


@pytest.fixture
def space():
    return CardSpace.build(CARDS, TAGS, LABELS, min_df=2)


def test_card_text_hides_name_and_reminder_text():
    assert card_text(CARDS["cat3"]) == "when cardname enters, create two 1/1 cat tokens."
    assert card_text(card("Arahbo, the First Fang", "", "Arahbo gets +1/+1.")) == (
        "cardname gets +1/+1."
    )
    assert card_text(CARDS["land"]).strip() == ""
    assert "+1/+1" in text_features(CARDS["cat1"]) and "+1/+1 counter" in text_features(
        CARDS["cat2"]
    )


def test_theme_finds_the_tribe(space):
    deck = {"cat1": 4, "cat2": 4, "land": 20}
    theme = space.theme(deck, is_land)
    assert "Cat" in space.top_features(theme, 3)
    sim = space.similarity(theme)
    ranked = [space.ids[i] for i in np.argsort(-sim) if space.ids[i] not in deck]
    assert ranked[0] in ("cat3", "cat4")  # another Cat, not a Goblin or a burn spell
    assert ranked.index("cat4") < ranked.index("gob2")
    assert "Cat" in space.shared("cat4", theme)
    assert "anthem" in space.theme_tags(theme)


def test_theme_scores_leave_the_card_out(space):
    scores = space.theme_scores({"cat1": 4, "cat2": 4, "cat3": 2, "bolt": 4, "land": 20}, is_land)
    assert set(scores) == {"cat1", "cat2", "cat3", "bolt"}
    assert min(scores, key=scores.get) == "bolt"  # the off-theme card


def test_scale_is_log_rank():
    mask = np.array([True, True, True, True, False])
    s = scale(np.array([0.9, 0.1, 0.5, 0.5, 9.0]), mask)
    assert s[0] == pytest.approx(math.log(4 / 1))
    assert s[2] == s[3] == pytest.approx(math.log(4 / 2.5))  # tied: average rank
    assert s[4] == 0  # outside the mask


def test_blend_moves_from_fit_to_theme(space):
    deck = {"cat1": 4, "cat2": 4}
    mask = np.array([c not in deck and c != "land" for c in space.ids])
    fit = np.array([1.0 if c == "bolt" else 0.0 for c in space.ids])  # tournaments: Bolt
    theme = space.theme(deck, is_land)
    best = lambda w: space.ids[int(np.argmax(space.blend(fit, theme, mask, w)[0]))]  # noqa: E731
    assert best(0.0) == "bolt"
    assert best(1.0) in ("cat3", "cat4")


def test_cooc_fit_matches_recommend(space):
    decks = [["cat1", "cat2", "cat3"]] * 3 + [["gob1", "gob2", "bolt"]] * 3
    cooc = CoOccurrence(decks)
    fit = space.cooc_fit(cooc, ["cat1", "cat2"], min_decks=1)
    rec = {s.oracle_id: s.score for s in cooc.recommend(["cat1", "cat2"], min_decks=1)}
    assert fit[space.index["cat3"]] == pytest.approx(rec["cat3"])
    assert fit[space.index["gob1"]] <= 0


def test_core_share_and_theme_rows():
    model = FormatModel.__new__(FormatModel)  # only _is_theme's needs: feats.is_land

    class Feats:
        def is_land(self, c):
            return c == "land"

    model.feats = Feats()
    deck = {"cat1": 4, "cat2": 4, "bolt": 4, "shock": 4, "land": 20}
    core = {"cat1", "cat2"}
    assert _core_share(deck, ["cat1", "bolt"], core) == 0.5
    row = {"tag_ids": ["anthem"]}
    assert model._is_theme(deck, row, ["cat1"], core, {"anthem"})  # a theme tag
    assert model._is_theme(deck, {"tag_ids": ["x"]}, ["cat1", "cat2"], core, set())
    assert not model._is_theme(deck, {"tag_ids": ["x"]}, ["bolt", "shock"], core, set())
    assert not model._is_theme(deck, {"tag_ids": []}, ["cat1"], core, {"anthem"})  # curve rows


def test_hide_cards_test_with_embeddings():
    decks = synthetic_decks()
    groups = {"a": "Elf", "b": "Goblin", "c": "Zombie", "s": "Human"}
    ids = {c for d in decks.values() for c in d if not c.startswith("land")}
    cards = {c: card(c, f"Creature — {groups[c[0]]}", f"{groups[c[0]]}s get +1/+1.") for c in ids}
    space = CardSpace.build(cards, {}, {}, min_df=2)
    is_land = lambda c: c.startswith("land")  # noqa: E731
    result = hide_cards_test(decks, is_land, hide=3, space=space, max_test=30)
    assert {"25% theme", "50% theme", "theme only"} <= set(result)
    assert result["cooccurrence"]["recall@10"] > result["popularity"]["recall@10"]
    assert result["theme only"]["recall@10"] > result["popularity"]["recall@10"]
    unseen = hide_cards_test(decks, is_land, hide=3, space=space, unseen_share=0.1, max_test=30)
    assert unseen["unseen_cards"] > 0 and unseen["test_decks"] > 0
    assert unseen["cooccurrence"]["recall@25"] == 0  # never played: co-occurrence is blind
    assert unseen["theme only"]["recall@25"] > 0
