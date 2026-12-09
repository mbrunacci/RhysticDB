"""Deck statistics: mana curve, land count, average mana value, colored mana symbols."""

from __future__ import annotations

import re

CURVE_BUCKETS = ["0", "1", "2", "3", "4", "5", "6", "7+"]
PIP_RE = re.compile(r"\{([^}]+)\}")
COLORS = "WUBRG"


def front_type(card: dict) -> str:
    return (card.get("type_line") or "").split(" // ")[0]


def is_land(card: dict) -> bool:
    return "Land" in front_type(card)


def pips(mana_cost: str) -> dict[str, int]:
    """Colored symbols in a mana cost. Hybrid {W/U} counts for both colors,
    Phyrexian {W/P} for its color, {C} for colorless; generic and X are skipped."""
    out: dict[str, int] = {}
    for sym in PIP_RE.findall(mana_cost or ""):
        for part in sym.split("/"):
            if part in COLORS or part == "C":
                out[part] = out.get(part, 0) + 1
    return out


def deck_stats(rows: list[dict], boards: tuple[str, ...] = ("main",)) -> dict:
    """rows: card dicts with 'board' and 'quantity' (as in service.detail)."""
    curve = {b: {"creature": 0, "other": 0} for b in CURVE_BUCKETS}
    pip_totals = {c: 0 for c in COLORS + "C"}
    lands = nonlands = 0
    mv_sum = 0.0
    for r in rows:
        if r["board"] not in boards:
            continue
        q = r["quantity"]
        if is_land(r):
            lands += q
            continue
        nonlands += q
        mv = int(r.get("cmc") or 0)
        mv_sum += (r.get("cmc") or 0) * q
        bucket = CURVE_BUCKETS[min(mv, 7)]
        curve[bucket]["creature" if "Creature" in front_type(r) else "other"] += q
        for color, n in pips(r.get("mana_cost") or "").items():
            pip_totals[color] += n * q
    return {
        "boards": list(boards),
        "curve": [{"mv": b, **curve[b]} for b in CURVE_BUCKETS],
        "lands": lands,
        "nonlands": nonlands,
        "average_mv": round(mv_sum / nonlands, 2) if nonlands else None,
        "pips": {c: n for c, n in pip_totals.items() if n},
    }
