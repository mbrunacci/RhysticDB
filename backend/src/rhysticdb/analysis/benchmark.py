"""Compare a deck with the most similar competitive decks: "decks like yours run 8 removal,
you have 4". Similarity is cosine similarity of the profile vectors (features.vector).

Counts are scaled to 60 cards, so a half-built deck is compared fairly with full decks.
Identical lists are profiled once (tournament data has many copies of the same list).
"""

from __future__ import annotations

import math
import statistics

from rhysticdb.analysis.features import CardFeatures, Deck, Profile, profile, vector
from rhysticdb.decks.stats import CURVE_BUCKETS

PER = 60  # counts are shown per 60 cards


def _quantile(values: list[float], q: float) -> float:
    s = sorted(values)
    if not s:
        return 0.0
    pos = (len(s) - 1) * q
    lo, hi = math.floor(pos), math.ceil(pos)
    return s[lo] + (s[hi] - s[lo]) * (pos - lo)


def _sparse(p: Profile) -> tuple[dict, float]:
    """The profile vector as {key: value} without zeros, plus its length."""
    tag_ids = sorted(p.tag_counts)
    dense = vector(p, tag_ids)
    keys = [("curve", i) for i in range(len(p.curve))] + [("lands",), ("mv",)]
    keys += [("tag", t) for t in tag_ids]
    vec = {k: v for k, v in zip(keys, dense, strict=True) if v}
    return vec, math.sqrt(sum(v * v for v in vec.values()))


class ProfileIndex:
    """Profiles of many decks, built once, for fast nearest-deck lookups."""

    def __init__(self, decks: dict[int, Deck], feats: CardFeatures):
        self.feats = feats
        by_list: dict[tuple, list[int]] = {}
        for deck_id, deck in decks.items():
            by_list.setdefault(tuple(sorted(deck.items())), []).append(deck_id)
        self.lists = []  # (deck ids with this exact list, profile, sparse vector, norm)
        for key, ids in by_list.items():
            p = profile(dict(key), feats)
            vec, norm = _sparse(p)
            self.lists.append((ids, p, vec, norm))

    def nearest(self, p: Profile, k: int) -> list[tuple[list[int], Profile, float]]:
        vec, norm = _sparse(p)
        if not norm:
            return []
        scored = []
        for ids, other, ovec, onorm in self.lists:
            if not onorm:
                continue
            dot = sum(v * ovec.get(key, 0.0) for key, v in vec.items())
            scored.append((dot / (norm * onorm), ids, other))
        scored.sort(key=lambda s: -s[0])
        return [(ids, other, sim) for sim, ids, other in scored[:k]]


def gap_report(
    deck: Deck,
    decks: dict[int, Deck] | ProfileIndex,
    feats: CardFeatures,
    k: int = 25,
    min_presence: float = 0.5,
    top: int = 10,
) -> dict:
    """The k most similar distinct lists, and where this deck differs most from them.

    Rows cover lands, average mana value, spells per mana value (the curve) and every tag
    that at least `min_presence` of the similar lists use, per 60 cards, sorted by how far
    the deck is outside their typical range (the middle half). Tags with exactly the same
    numbers are merged into one row."""
    index = decks if isinstance(decks, ProfileIndex) else ProfileIndex(decks, feats)
    mine = profile(deck, feats)
    near = index.nearest(mine, k)
    if not near or not mine.total:
        return {"neighbours": [], "rows": [], "per": PER}
    profiles = [p for _, p, _ in near]

    def per60(count: float, p: Profile) -> float:
        return round(count * PER / p.total, 1) if p.total else 0.0

    def row(key: str, label: str, you: float, values: list[float]) -> dict:
        is_tag = not (key in ("lands", "mv") or key.startswith("curve:"))
        low, mid, high = (round(_quantile(values, q), 1) for q in (0.25, 0.5, 0.75))
        spread = max(high - low, 1.0)
        outside = 0.0 if low <= you <= high else min(abs(you - low), abs(you - high)) / spread
        return {"key": key, "label": label, "you": you, "typical": mid, "low": low,
                "high": high, "outside": round(outside, 2), "same_as": [],
                "tag_ids": [key] if is_tag else []}  # fmt: skip

    rows = [
        row("lands", "Lands", per60(mine.lands, mine), [per60(p.lands, p) for p in profiles]),
        row("mv", "Average mana value", round(mine.average_mv, 2),
            [round(p.average_mv, 2) for p in profiles]),
    ]  # fmt: skip
    for i, bucket in enumerate(CURVE_BUCKETS):
        present = sum(1 for p in profiles if p.curve[i]) / len(profiles)
        if present >= min_presence or mine.curve[i]:
            name = "0-mana spells" if bucket == "0" else f"{bucket}-drops"
            rows.append(row(f"curve:{i}", name, per60(mine.curve[i], mine),
                            [per60(p.curve[i], p) for p in profiles]))  # fmt: skip
    tag_ids = {t for p in profiles for t in p.tag_counts}
    for t in sorted(tag_ids, key=lambda t: feats.tag_labels.get(t, t)):
        if sum(1 for p in profiles if p.tag_counts.get(t)) / len(profiles) < min_presence:
            continue
        rows.append(row(t, feats.tag_labels.get(t, t), per60(mine.tag_counts.get(t, 0), mine),
                        [per60(p.tag_counts.get(t, 0), p) for p in profiles]))  # fmt: skip

    # Merge tags that tell the same story (identical numbers), keeping the shortest label.
    merged: dict[tuple, dict] = {}
    for r in rows:
        key = (r["you"], r["typical"], r["low"], r["high"])
        if not r["tag_ids"]:  # lands, mana value and curve rows are never merged
            merged[r["key"]] = r
            continue
        if key not in merged:
            merged[key] = r
            continue
        keep = merged[key]
        if len(r["label"]) < len(keep["label"]):
            r["same_as"] = keep["same_as"] + [keep["label"]]
            r["tag_ids"] = keep["tag_ids"] + r["tag_ids"]
            merged[key] = r
        else:
            keep["same_as"].append(r["label"])
            keep["tag_ids"] += r["tag_ids"]
    rows = list(merged.values())
    rows.sort(key=lambda r: (-r["outside"], -abs(r["you"] - r["typical"])))
    return {
        "neighbours": [
            {"deck_ids": ids[:5], "copies": len(ids), "similarity": round(s, 3)}
            for ids, _, s in near
        ],  # fmt: skip
        "rows": rows[:top],
        "lands": next(r for r in rows if r["key"] == "lands"),  # always, for the mana report
        "median_similarity": round(statistics.median(s for _, _, s in near), 3),
        "per": PER,
    }
