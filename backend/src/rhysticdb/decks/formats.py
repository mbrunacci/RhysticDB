"""Format rules for 60-card constructed, and deck/cube validation."""

from __future__ import annotations

import re
from dataclasses import dataclass

# Scryfall legality keys we support, with display names. Commander-style (singleton,
# 100-card) formats are left out on purpose: this project is about 60-card decks and cube.
FORMATS = {
    "standard": "Standard",
    "pioneer": "Pioneer",
    "modern": "Modern",
    "legacy": "Legacy",
    "vintage": "Vintage",
    "pauper": "Pauper",
    "premodern": "Premodern",
    "oldschool": "Old School",
    "historic": "Historic",
    "timeless": "Timeless",
    "alchemy": "Alchemy",
    "penny": "Penny Dreadful",
}

DECK_MIN_MAIN = 60
SIDEBOARD_MAX = 15
DEFAULT_COPY_LIMIT = 4
ADDABLE = ("legal", "restricted")

_NUMBERS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
            "nine": 9, "ten": 10}  # fmt: skip
_UP_TO_RE = re.compile(r"a deck can have up to (\w+) cards named", re.I)


def copy_limit(card: dict) -> int | None:
    """Max copies of a card across main + sideboard. None means unlimited."""
    type_line = card.get("type_line") or ""
    text = card.get("oracle_text") or ""
    if "Basic" in type_line and "Land" in type_line:
        return None
    if "A deck can have any number of cards named" in text:
        return None
    if m := _UP_TO_RE.search(text):
        return _NUMBERS.get(m.group(1).lower(), DEFAULT_COPY_LIMIT)
    return DEFAULT_COPY_LIMIT


def legality(card: dict, fmt: str) -> str:
    return (card.get("legalities") or {}).get(fmt, "not_legal")


def check_addable(card: dict, fmt: str | None) -> str | None:
    """None if the card may be added to a collection with this format, else the reason."""
    if not fmt:
        return None
    status = legality(card, fmt)
    if status in ADDABLE:
        return None
    label = FORMATS.get(fmt, fmt)
    return f"{card['name']} is {status.replace('_', ' ')} in {label}"


@dataclass
class Issue:
    level: str  # "error" or "warning"
    message: str
    oracle_id: str | None = None

    def as_dict(self) -> dict:
        return {"level": self.level, "message": self.message, "oracle_id": self.oracle_id}


def validate(kind: str, fmt: str | None, rows: list[dict]) -> list[Issue]:
    """rows: card dicts with extra 'board' and 'quantity' keys."""
    issues: list[Issue] = []
    label = FORMATS.get(fmt, fmt) if fmt else None
    totals: dict[str, int] = {}
    cards: dict[str, dict] = {}
    board_size = {"main": 0, "side": 0, "maybe": 0}
    for r in rows:
        board_size[r["board"]] += r["quantity"]
        if r["board"] != "maybe":  # maybeboard doesn't count toward any rule
            totals[r["oracle_id"]] = totals.get(r["oracle_id"], 0) + r["quantity"]
            cards[r["oracle_id"]] = r

    for oid, qty in totals.items():
        card = cards[oid]
        if fmt:
            status = legality(card, fmt)
            if status not in ADDABLE:
                issues.append(
                    Issue("error", f"{card['name']}: {status.replace('_', ' ')} in {label}", oid)
                )
            elif status == "restricted" and qty > 1:
                issues.append(
                    Issue("error", f"{card['name']}: restricted in {label}, max 1 copy", oid)
                )
        limit = 1 if kind == "cube" else copy_limit(card)
        if limit is not None and qty > limit:
            if kind == "cube":
                issues.append(
                    Issue("warning", f"{card['name']}: {qty} copies in a singleton cube", oid)
                )
            elif not (fmt and legality(card, fmt) == "restricted"):
                where = " (main + sideboard)" if kind == "deck" else ""
                issues.append(
                    Issue("error", f"{card['name']}: {qty} copies{where}, max {limit}", oid)
                )

    if kind == "deck":
        if board_size["main"] < DECK_MIN_MAIN:
            issues.append(
                Issue(
                    "warning",
                    f"Main deck has {board_size['main']} cards, needs at least {DECK_MIN_MAIN}",
                )
            )
        if board_size["side"] > SIDEBOARD_MAX:
            issues.append(
                Issue("error", f"Sideboard has {board_size['side']} cards, max {SIDEBOARD_MAX}")
            )
    return issues
