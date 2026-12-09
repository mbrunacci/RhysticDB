"""The hide-cards test: how good are the suggestions, measured on real decks.

Split decks into train and test. For each test deck, hide a few of its non-land cards,
ask the recommender for suggestions from what's left, and see where the hidden cards
rank. recall@N = share of hidden cards found in the top N; MRR = mean of 1/rank of the
first hidden card found (1.0 = always first). Every method is compared with a
"most popular cards" baseline: a method is only useful if it beats that.
"""

from __future__ import annotations

import random
from collections.abc import Callable

from rhysticdb.analysis.cooccurrence import CoOccurrence
from rhysticdb.analysis.features import Deck


def hide_cards_test(
    decks: dict[int, Deck],
    is_land: Callable[[str], bool],
    hide: int = 3,
    test_share: float = 0.2,
    top_n: tuple[int, ...] = (10, 25),
    seed: int = 0,
    max_test: int | None = None,
) -> dict:
    rng = random.Random(seed)
    ids = sorted(decks)
    rng.shuffle(ids)
    n_test = max(1, int(len(ids) * test_share))
    test, train = ids[:n_test], ids[n_test:]
    if max_test is not None:
        test = test[:max_test]  # the model still learns from the whole training split
    model = CoOccurrence(decks[i].keys() for i in train)
    nonland = lambda c: not is_land(c)  # noqa: E731
    depth = max(top_n)

    methods = {"cooccurrence": {}, "popularity": {}}
    for m in methods.values():
        m.update({f"recall@{n}": 0.0 for n in top_n}, mrr=0.0)
    tested = 0
    for i in test:
        spells = sorted(c for c in decks[i] if nonland(c))
        if len(spells) <= hide:  # keep at least one spell to recommend from
            continue
        hidden = set(rng.sample(spells, hide))
        rest = [c for c in decks[i] if c not in hidden]
        ranked = {
            "cooccurrence": [s.oracle_id for s in model.recommend(rest, top=depth, min_decks=1,
                                                                   allow=nonland)],
            "popularity": model.popular(exclude=rest, top=depth, allow=nonland),
        }  # fmt: skip
        for name, ranking in ranked.items():
            m = methods[name]
            for n in top_n:
                m[f"recall@{n}"] += len(hidden & set(ranking[:n])) / hide
            first = next((pos for pos, c in enumerate(ranking, 1) if c in hidden), None)
            m["mrr"] += 1 / first if first else 0.0
        tested += 1
    for m in methods.values():
        for key in m:
            m[key] = round(m[key] / tested, 3) if tested else None
    return {"train_decks": len(train), "test_decks": tested, "hidden_per_deck": hide, **methods}
