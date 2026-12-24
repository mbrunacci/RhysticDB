"""Parse pasted deck lists from the usual sources.

Understands (and mixes freely):
    4 Lightning Bolt                 plain
    4x Lightning Bolt                with x
    Lightning Bolt                   no quantity = 1
    4 Lightning Bolt (2X2) 117       MTG Arena / Moxfield (set code and number ignored)
    4 Lightning Bolt [2X2]           set in brackets
    1 Ajani, Nacatl Pariah *F*       foil markers ignored
    SB: 2 Duress                     sideboard prefix
    Deck / Sideboard / Maybeboard    section headers (also "Sideboard:" and "// Sideboard")
    blank line between main and side MTGO export style (only when no headers are used)
    # comment or // comment          ignored
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

SECTIONS = {
    "deck": "main",
    "main": "main",
    "maindeck": "main",
    "mainboard": "main",
    "main deck": "main",
    "commander": "main",
    "sideboard": "side",
    "side": "side",
    "sb": "side",
    "companion": "side",
    "maybeboard": "maybe",
    "maybe": "maybe",
    "considering": "maybe",
}
IGNORED_SECTIONS = {"about", "tokens"}

QTY_RE = re.compile(r"^(\d+)\s*[xX]?\s+(.+)$")
# "(2X2) 117" (Arena, Moxfield) or "[2X2]" after the name: the set and collector number.
SET_SUFFIX_RE = re.compile(
    r"\s+(?:\((?P<set>[A-Za-z0-9]{2,6})\)(?:\s+(?P<num>[\w\-★]+))?|\[(?P<set2>[A-Za-z0-9]{2,6})\])\s*$"
)
FOIL_RE = re.compile(r"\s+\*[A-Za-z]\*\s*$")


@dataclass
class ParsedEntry:
    name: str
    quantity: int
    board: str
    line: int
    set_code: str | None = None  # printing, when the list names one
    collector_number: str | None = None


@dataclass
class ParseResult:
    entries: list[ParsedEntry] = field(default_factory=list)
    errors: list[tuple[int, str]] = field(default_factory=list)  # (line number, text)


def _section(line: str) -> str | None:
    text = line.strip().lstrip("/").strip().rstrip(":").strip().lower()
    if text in SECTIONS:
        return SECTIONS[text]
    if text in IGNORED_SECTIONS:
        return "ignore"
    return None


def _clean_name(name: str) -> tuple[str, str | None, str | None]:
    """The card name without foil marks and set suffix, plus the set code and number."""
    name = FOIL_RE.sub("", name)
    m = SET_SUFFIX_RE.search(name)
    if not m:
        return name.strip(), None, None
    set_code = (m.group("set") or m.group("set2")).upper()
    return name[: m.start()].strip(), set_code, m.group("num")


def parse_list(text: str) -> ParseResult:
    result = ParseResult()
    board = "main"
    used_headers = False
    seen_cards = False
    for lineno, raw in enumerate(text.splitlines(), start=1):
        line = raw.strip()
        if not line:
            # MTGO style: first blank line after the main deck starts the sideboard.
            if not used_headers and seen_cards and board == "main":
                board = "side"
            continue

        section = _section(line)
        if section is not None:
            used_headers = True
            board = section
            continue
        if board == "ignore" or line.startswith("#") or line.startswith("//"):
            continue

        entry_board = board
        if line[:3].upper() == "SB:":
            entry_board, line = "side", line[3:].strip()

        m = QTY_RE.match(line)
        qty, name = (int(m.group(1)), m.group(2)) if m else (1, line)
        name, set_code, number = _clean_name(name)
        if not name or qty < 1:
            result.errors.append((lineno, raw))
            continue
        result.entries.append(ParsedEntry(name, qty, entry_board, lineno, set_code, number))
        seen_cards = True
    return result
