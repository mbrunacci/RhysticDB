"""The hide-cards test: how good are the suggestions, measured on real decks.

Split decks into train and test. For each test deck, hide a few of its non-land cards,
ask the recommender for suggestions from what's left, and see where the hidden cards
rank. recall@N = share of hidden cards found in the top N; MRR = mean of 1/rank of the
first hidden card found (1.0 = always first). Every method is compared with a
"most popular cards" baseline: a method is only useful if it beats that.

With `unseen_share`, the test pretends a random share of the cards were never played: they
are removed from the training decks, and only those cards are hidden. That is the niche
deck's situation (cards no tournament deck plays), where co-occurrence can't help at all
and only the card's content can.
"""

from __future__ import annotations

import random
from collections.abc import Callable

import numpy as np

from rhysticdb.analysis.cooccurrence import CoOccurrence
from rhysticdb.analysis.embeddings import CardSpace
from rhysticdb.analysis.features import Deck

# Methods that need card embeddings: name -> weight of the theme side (0 = co-occurrence only).
BLENDS = {"25% theme": 0.25, "50% theme": 0.5, "75% theme": 0.75, "theme only": 1.0}


def hide_cards_test(
    decks: dict[int, Deck],
    is_land: Callable[[str], bool],
    hide: int = 3,
    test_share: float = 0.2,
    top_n: tuple[int, ...] = (10, 25),
    seed: int = 0,
    max_test: int | None = None,
    space: CardSpace | None = None,
    colors: Callable[[str], frozenset] | None = None,
    unseen_share: float = 0.0,
) -> dict:
    """`space` (card embeddings for the format's cards) adds the blended methods; `colors`
    gives a card's colour identity, so every method only suggests cards within the deck's
    colours, as the app does."""
    rng = random.Random(seed)
    ids = sorted(decks)
    rng.shuffle(ids)
    n_test = max(1, int(len(ids) * test_share))
    test, train = ids[:n_test], ids[n_test:]
    unseen: set[str] = set()
    if unseen_share:
        played: dict[str, int] = {}
        for i in train:
            for c in decks[i]:
                played[c] = played.get(c, 0) + 1
        pool = sorted(c for c, n in played.items() if n >= 5 and not is_land(c))
        unseen = set(rng.sample(pool, max(1, int(len(pool) * unseen_share))))
        test = [i for i in test if unseen & set(decks[i])]
    if max_test is not None:
        test = test[:max_test]  # the model still learns from the whole training split
    model = CoOccurrence([c for c in decks[i] if c not in unseen] for i in train)
    cards = space
    nonland = lambda c: not is_land(c)  # noqa: E731
    depth = max(top_n)

    names = ["cooccurrence", "popularity"] + (list(BLENDS) if cards else [])
    methods = {n: {f"recall@{k}": 0.0 for k in top_n} | {"mrr": 0.0} for n in names}
    tested = 0
    for i in test:
        spells = sorted(c for c in decks[i] if nonland(c))
        hideable = [c for c in spells if c in unseen] if unseen else spells
        if len(spells) <= hide or not hideable:  # keep at least one spell to recommend from
            continue
        hidden = set(rng.sample(hideable, min(hide, len(hideable))))
        rest = [c for c in decks[i] if c not in hidden]
        deck_colors = frozenset().union(*(colors(c) for c in rest)) if colors else None

        def allow(c: str, deck_colors=deck_colors) -> bool:
            return nonland(c) and (deck_colors is None or colors(c) <= deck_colors)

        ranked = {
            "cooccurrence": [s.oracle_id for s in model.recommend(rest, top=depth, min_decks=1,
                                                                   allow=allow)],
            "popularity": model.popular(exclude=rest, top=depth, allow=allow),
        }  # fmt: skip
        if cards:
            ranked.update(_embedding_rankings(cards, model, rest, allow, is_land, depth))
        for name, ranking in ranked.items():
            m = methods[name]
            for n in top_n:
                m[f"recall@{n}"] += len(hidden & set(ranking[:n])) / len(hidden)
            first = next((pos for pos, c in enumerate(ranking, 1) if c in hidden), None)
            m["mrr"] += 1 / first if first else 0.0
        tested += 1
    for m in methods.values():
        for key in m:
            m[key] = round(m[key] / tested, 3) if tested else None
    return {"train_decks": len(train), "test_decks": tested, "hidden_per_deck": hide,
            "unseen_cards": len(unseen), **methods}  # fmt: skip


def _embedding_rankings(cards, cooc, rest, allow, is_land, depth) -> dict[str, list[str]]:
    have = set(rest)
    mask = np.array([allow(c) and c not in have for c in cards.ids])
    if not mask.any():
        return {n: [] for n in BLENDS}
    fit = cards.cooc_fit(cooc, rest, min_decks=1)
    theme = cards.theme({c: 1 for c in rest}, is_land)
    out = {}
    for name, w in BLENDS.items():
        score, _, _ = cards.blend(fit, theme, mask, w)
        out[name] = [cards.ids[j] for j in np.argsort(-score)[:depth] if mask[j]]
    return out
