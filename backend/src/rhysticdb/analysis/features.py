"""What we measure per deck: mana curve, lands, colours and functional tag counts."""

from __future__ import annotations

import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass, field

from rhysticdb.cards import repo as cards
from rhysticdb.decks.stats import CURVE_BUCKETS, front_type

Deck = dict[str, int]  # oracle_id -> copies


class CardFeatures:
    """Card facts for a set of cards, loaded once and reused for many decks."""

    def __init__(self, conn: sqlite3.Connection, oracle_ids: Iterable[str]):
        self.info: dict[str, dict] = {}
        self.tags: dict[str, set[str]] = {}
        self.tag_labels: dict[str, str] = {}
        self.add(conn, oracle_ids)

    def add(self, conn: sqlite3.Connection, oracle_ids: Iterable[str]) -> None:
        """Load facts for more cards (e.g. a user's deck with cards no tournament deck plays)."""
        ids = [i for i in dict.fromkeys(oracle_ids) if i not in self.info]
        self.info.update(cards.get_cards(conn, ids))
        for i in range(0, len(ids), 500):
            chunk = ids[i : i + 500]
            # Visible tags of each card plus their visible ancestors ("spot removal" -> "removal").
            q = f"""SELECT ct.oracle_id, anc.id AS tag_id, anc.label
                    FROM card_tags ct
                    JOIN tags child ON child.id = ct.tag_id AND child.hidden = 0
                    JOIN tag_closure tc ON tc.tag_id = ct.tag_id
                    JOIN tags anc ON anc.id = tc.ancestor_id AND anc.hidden = 0
                    WHERE ct.oracle_id IN ({",".join("?" * len(chunk))})"""
            for r in conn.execute(q, chunk):
                self.tags.setdefault(r["oracle_id"], set()).add(r["tag_id"])
                self.tag_labels[r["tag_id"]] = r["label"]

    def name(self, oid: str) -> str:
        return (self.info.get(oid) or {}).get("name", oid)

    def is_land(self, oid: str) -> bool:
        return "Land" in front_type(self.info.get(oid) or {})

    def is_basic_land(self, oid: str) -> bool:
        t = front_type(self.info.get(oid) or {})
        return "Basic" in t and "Land" in t


@dataclass
class Profile:
    total: int = 0
    lands: int = 0
    nonlands: int = 0
    mv_sum: float = 0.0
    curve: list[int] = field(default_factory=lambda: [0] * len(CURVE_BUCKETS))
    tag_counts: dict[str, int] = field(default_factory=dict)  # copies carrying each tag

    @property
    def average_mv(self) -> float:
        return self.mv_sum / self.nonlands if self.nonlands else 0.0


def profile(deck: Deck, feats: CardFeatures) -> Profile:
    p = Profile()
    for oid, qty in deck.items():
        p.total += qty
        for tag in feats.tags.get(oid, ()):
            p.tag_counts[tag] = p.tag_counts.get(tag, 0) + qty
        if feats.is_land(oid):
            p.lands += qty
            continue
        cmc = (feats.info.get(oid) or {}).get("cmc") or 0
        p.nonlands += qty
        p.mv_sum += cmc * qty
        p.curve[min(int(cmc), len(CURVE_BUCKETS) - 1)] += qty
    return p


def vector(p: Profile, tag_ids: list[str]) -> list[float]:
    """Numbers for comparing decks: curve shape, land share, average mana value and the
    share of the deck carrying each tag. All roughly on a 0..1 scale."""
    total = p.total or 1
    nonlands = p.nonlands or 1
    return (
        [c / nonlands for c in p.curve]
        + [p.lands / total, min(p.average_mv / 6, 1.0)]
        + [p.tag_counts.get(t, 0) / total for t in tag_ids]
    )
