"""Synergy from co-occurrence: which cards are played together more often than chance.

We use normalised pointwise mutual information (NPMI), between -1 and 1:
  1   = the two cards always appear together
  0   = independent (as often as chance predicts)
  < 0 = they avoid each other (usually: different archetypes)
Pairs seen together fewer than `min_together` times are treated as unknown.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field


@dataclass
class Suggestion:
    oracle_id: str
    score: float
    decks: int  # how many decks play the card
    because: list[tuple[str, float]] = field(default_factory=list)  # (deck card, npmi), best first


class CoOccurrence:
    def __init__(self, decks: Iterable[Iterable[str]], min_together: int = 2):
        self.n = 0
        self.count: Counter = Counter()
        self.partners: dict[str, Counter] = defaultdict(Counter)
        self.min_together = min_together
        for deck in decks:
            items = sorted(set(deck))
            self.n += 1
            self.count.update(items)
            for i, a in enumerate(items):
                pa = self.partners[a]
                for b in items[i + 1 :]:
                    pa[b] += 1
                    self.partners[b][a] += 1

    def together(self, a: str, b: str) -> int:
        return self.partners.get(a, {}).get(b, 0)

    def npmi(self, a: str, b: str) -> float | None:
        nab = self.together(a, b)
        if nab < self.min_together or not self.n:
            return None
        p_ab = nab / self.n
        if p_ab >= 1:
            return 1.0
        p_a, p_b = self.count[a] / self.n, self.count[b] / self.n
        return math.log(p_ab / (p_a * p_b)) / -math.log(p_ab)

    def deck_synergy(self, deck: Iterable[str]) -> dict:
        """Average NPMI over the deck's card pairs we have data for, and how many those are."""
        items = sorted(set(deck))
        values = []
        pairs = 0
        for i, a in enumerate(items):
            for b in items[i + 1 :]:
                pairs += 1
                v = self.npmi(a, b)
                if v is not None:
                    values.append(v)
        return {
            "synergy": sum(values) / len(values) if values else None,
            "coverage": len(values) / pairs if pairs else 0.0,
        }

    def recommend(
        self,
        deck: Iterable[str],
        top: int = 20,
        min_decks: int = 3,
        allow: Callable[[str], bool] | None = None,
    ) -> list[Suggestion]:
        """Cards not in the deck, ranked by their average NPMI with the deck's cards.
        A deck card with no data for a candidate counts as 0 (no evidence either way).
        Only cards with positive evidence are returned; `because` lists the deck cards
        that pull a suggestion in most (positive NPMI only)."""
        cards = set(deck)
        if not cards:
            return []
        sums: dict[str, float] = defaultdict(float)
        reasons: dict[str, list] = defaultdict(list)
        for d in cards:
            for c, nab in self.partners.get(d, {}).items():
                if c in cards or nab < self.min_together or self.count[c] < min_decks:
                    continue
                if allow is not None and not allow(c):
                    continue
                v = self.npmi(c, d)
                if v is None:
                    continue
                sums[c] += v
                reasons[c].append((d, v))
        positive = [(c, s) for c, s in sums.items() if s > 0]
        ranked = sorted(positive, key=lambda kv: (-kv[1], -self.count[kv[0]], kv[0]))[:top]
        return [
            Suggestion(
                c,
                s / len(cards),
                self.count[c],
                sorted((r for r in reasons[c] if r[1] > 0), key=lambda r: -r[1])[:3],
            )
            for c, s in ranked
        ]

    def popular(
        self, exclude: Iterable[str] = (), top: int = 20, allow: Callable[[str], bool] | None = None
    ) -> list[str]:
        """Baseline: the most played cards (for comparing in evaluation)."""
        skip = set(exclude)
        out = []
        for c, _ in self.count.most_common():
            if c in skip or (allow is not None and not allow(c)):
                continue
            out.append(c)
            if len(out) == top:
                break
        return out
