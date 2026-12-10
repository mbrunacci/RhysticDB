"""Compare two decks (or a deck and an archetype's average) by what they do: lands, average mana
value, the curve and functional tags, all per 60 cards so different sizes compare fairly.

A side is one deck or several (an archetype's decklists); several are averaged. For a single
deck each tag row also names the cards that carry the tag, so you can see *why* it differs.
"""

from __future__ import annotations

from rhysticdb.analysis.features import CardFeatures, Deck, profile
from rhysticdb.decks.stats import CURVE_BUCKETS

PER = 60


def side_numbers(decks: list[Deck], feats: CardFeatures) -> dict:
    """Average per-60 numbers of one or more decks: {key: value} plus labels and, for a
    single deck, the cards behind each tag."""
    values: dict[str, float] = {}
    n = len(decks)
    for deck in decks:
        p = profile(deck, feats)
        if not p.total:
            continue
        scale = PER / p.total
        add = {"lands": p.lands * scale, "mv": p.average_mv}
        add |= {f"curve:{i}": c * scale for i, c in enumerate(p.curve)}
        add |= {t: c * scale for t, c in p.tag_counts.items()}
        for k, v in add.items():
            values[k] = values.get(k, 0.0) + v / n
    cards: dict[str, list[dict]] = {}
    if n == 1:
        for oid, qty in decks[0].items():
            for t in feats.tags.get(oid, ()):
                cards.setdefault(t, []).append(
                    {"oracle_id": oid, "name": feats.name(oid), "quantity": qty}
                )
        for v in cards.values():
            v.sort(key=lambda c: (-c["quantity"], c["name"]))
    return {"values": values, "cards": cards, "decks": n}


def _label(key: str, feats: CardFeatures) -> tuple[str, str]:
    """(group, label) of a row key."""
    if key == "lands":
        return "basics", "Lands"
    if key == "mv":
        return "basics", "Average mana value"
    if key.startswith("curve:"):
        b = CURVE_BUCKETS[int(key[6:])]
        return "curve", "0-mana spells" if b == "0" else f"{b}-drops"
    return "tags", feats.tag_labels.get(key, key)


def compare(a: dict, b: dict, feats: CardFeatures) -> list[dict]:
    """Rows for every measurement either side has: lands and mana value first, then the
    curve in order, then tags by the size of the difference (largest first)."""
    keys = set(a["values"]) | set(b["values"])
    keys |= {"lands", "mv"} | {f"curve:{i}" for i in range(len(CURVE_BUCKETS))}
    rows = []
    for k in keys:
        group, label = _label(k, feats)
        va, vb = a["values"].get(k, 0.0), b["values"].get(k, 0.0)
        if group == "curve" and not va and not vb:
            continue
        digits = 2 if k == "mv" else 1
        rows.append(
            {
                "key": k,
                "group": group,
                "label": label,
                "a": round(va, digits),
                "b": round(vb, digits),
                "diff": round(va - vb, digits),
                "a_cards": a["cards"].get(k, []),
                "b_cards": b["cards"].get(k, []),
            }
        )
    order = {"basics": 0, "curve": 1, "tags": 2}
    rows.sort(
        key=lambda r: (
            order[r["group"]],
            r["key"] if r["group"] != "tags" else "",
            -abs(r["diff"]),
            r["label"],
        )
    )
    return rows
