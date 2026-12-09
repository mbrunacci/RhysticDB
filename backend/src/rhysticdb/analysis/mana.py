"""Mana base checks: how many lands, and enough sources of each colour.

Colour sources follow Frank Karsten's method ("How Many Sources Do You Need to Consistently
Cast Your Spells?"): for a spell with k coloured pips of one colour and mana value T, find the
fewest lands of that colour so that, on the play, in the games where you hit your first T
land drops, you have at least k of them by turn T at least 90% of the time. This is exact
hypergeometric maths, not a lookup table, so it works for any deck and land count. (Karsten's
published tables also model mulligans, so they can differ from these by a land or so.)

Only lands count as sources (no mana creatures or rituals). A fetch land counts for the
colours it can find: the basic land types named in its text, or every basic land type the deck
plays for "basic land card" fetches (Evolving Wilds, Prismatic Vista).

Land count: a straight line fitted on the format's tournament lists, as in Karsten's 60-card
rule of thumb: lands = a + b * average mana value + c * cheap card draw and ramp (mana value
2 or less), all per 60 cards.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from functools import lru_cache

from rhysticdb.analysis.features import CardFeatures, Deck

WUBRG = "WUBRG"
BASIC_TYPES = {"Plains": "W", "Island": "U", "Swamp": "B", "Mountain": "R", "Forest": "G"}
COLOR_WORDS = {"W": "white", "U": "blue", "B": "black", "R": "red", "G": "green"}
PIP_RE = re.compile(r"\{([^}]+)\}")
THRESHOLD = 0.9

# Scryfall Tagger tags by stable id (labels as reminders) for "cheap card draw and ramp"
CHEAP_HELPERS = (
    "a9b682a7-47ed-4d0d-8a2f-30e9d075525f",  # card advantage
    "42313c19-8be2-47d9-9d3a-99c39725b87d",  # cantrip
    "2f3e4ad7-5e60-41b4-bdbc-653f16869cf6",  # ramp
)


def pips(mana_cost: str) -> dict[str, int]:
    """Coloured pips of the front face, e.g. '{1}{G}{G}' -> {'G': 2}. Hybrid and Phyrexian
    symbols are left out: they can be paid in other ways."""
    out: dict[str, int] = {}
    for sym in PIP_RE.findall((mana_cost or "").split(" // ")[0]):
        if sym in WUBRG:
            out[sym] = out.get(sym, 0) + 1
    return out


@lru_cache(maxsize=4096)
def chance(sources: int, pips_needed: int, turn: int, lands: int, deck_size: int) -> float:
    """P(at least `pips_needed` coloured sources among the cards seen by `turn`, on the play)
    given at least `turn` lands among them (Karsten's condition: you hit your land drops)."""
    seen = min(deck_size, 7 + turn - 1)
    others = lands - sources
    spells = deck_size - lands
    need_lands = min(turn, lands)
    good = total = 0
    for a in range(min(sources, seen) + 1):  # coloured sources seen
        for b in range(min(others, seen - a) + 1):  # other lands seen
            rest = seen - a - b
            if rest > spells or a + b < need_lands:
                continue
            ways = math.comb(sources, a) * math.comb(others, b) * math.comb(spells, rest)
            total += ways
            if a >= pips_needed:
                good += ways
    return good / total if total else 0.0


def sources_needed(pips_needed: int, turn: int, lands: int, deck_size: int) -> int | None:
    """The fewest coloured sources for a 90% chance, or None if even all lands won't do."""
    for n in range(pips_needed, lands + 1):
        if chance(n, pips_needed, turn, lands, deck_size) >= THRESHOLD:
            return n
    return None


def land_colors(card: dict, deck_basic_colors: set[str]) -> set[str]:
    """Colours a land can provide, fetch lands included."""
    made = {c for c in card.get("produced_mana") or [] if c in WUBRG}
    if made:
        return made
    text = card.get("oracle_text") or ""
    if "earch your library for" not in text:
        return set()
    named = {col for word, col in BASIC_TYPES.items() if word in text}
    if named:
        return named
    return set(deck_basic_colors) if "basic land card" in text else set()


@dataclass
class ColorNeed:
    color: str
    sources: int
    needed: int | None  # None: impossible with this many lands
    pips: int
    turn: int
    card: str  # oracle_id of the most demanding spell
    chance: float  # with the sources the deck has now


def color_needs(deck: Deck, feats: CardFeatures) -> tuple[list[ColorNeed], dict[str, int]]:
    """Per colour the deck casts: its sources and what its most demanding spell needs."""
    lands = sum(q for c, q in deck.items() if feats.is_land(c))
    size = sum(deck.values())
    basics = {col for c in deck if feats.is_basic_land(c) for col in land_colors(
        feats.info.get(c) or {}, set())}  # fmt: skip
    sources = dict.fromkeys(WUBRG, 0)
    for c, q in deck.items():
        if feats.is_land(c):
            for col in land_colors(feats.info.get(c) or {}, basics):
                sources[col] += q
    worst: dict[str, tuple] = {}  # colour -> (needed or 99, pips, turn, card)
    for c in deck:
        info = feats.info.get(c) or {}
        if feats.is_land(c):
            continue
        turn = max(1, int(info.get("cmc") or 0))
        for col, k in pips(info.get("mana_cost") or "").items():
            need = sources_needed(k, turn, lands, size) if lands else None
            key = (99 if need is None else need, k, -turn)
            if col not in worst or key > worst[col][0]:
                worst[col] = (key, need, k, turn, c)
    out = []
    for col in (c for c in WUBRG if c in worst):
        _, need, k, turn, card = worst[col]
        now = chance(min(sources[col], lands), k, turn, lands, size) if lands else 0.0
        out.append(ColorNeed(col, sources[col], need, k, turn, card, round(now, 3)))
    return out, sources


def cheap_helpers(deck: Deck, feats: CardFeatures) -> int:
    """Copies of card draw and ramp spells of mana value 2 or less."""
    helpers = set(CHEAP_HELPERS)
    return sum(
        q for c, q in deck.items()
        if not feats.is_land(c) and (feats.info.get(c) or {}).get("cmc", 9) <= 2
        and feats.tags.get(c, set()) & helpers
    )  # fmt: skip


@dataclass
class LandModel:
    """lands per 60 = intercept + per_mv * average mana value + per_helper * helpers per 60."""

    intercept: float
    per_mv: float
    per_helper: float
    lists: int
    r2: float

    @classmethod
    def fit(cls, decks: list[Deck], feats: CardFeatures) -> LandModel | None:
        import numpy as np

        rows, ys = [], []
        for deck in decks:
            total = sum(deck.values())
            lands = sum(q for c, q in deck.items() if feats.is_land(c))
            spells = total - lands
            if not total or not spells:
                continue
            land60 = lands * 60 / total
            if not 14 <= land60 <= 30:  # landless combo and all-land decks play another game
                continue
            mv = sum((feats.info.get(c) or {}).get("cmc", 0) * q for c, q in deck.items()
                     if not feats.is_land(c)) / spells  # fmt: skip
            rows.append([1.0, mv, cheap_helpers(deck, feats) * 60 / total])
            ys.append(land60)
        if len(rows) < 20:
            return None
        x, y = np.array(rows), np.array(ys)
        coef, *_ = np.linalg.lstsq(x, y, rcond=None)
        resid = y - x @ coef
        r2 = 1 - float(resid @ resid) / float(((y - y.mean()) ** 2).sum())
        return cls(*(round(float(v), 3) for v in coef), len(rows), round(r2, 3))

    def predict(self, average_mv: float, helpers60: float) -> float:
        return self.intercept + self.per_mv * average_mv + self.per_helper * helpers60

    def as_dict(self) -> dict:
        return dict(self.__dict__)
