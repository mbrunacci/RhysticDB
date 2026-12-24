"""Import tournaments from the MTGODecklistCache archive (https://github.com/Badaro/MTGODecklistCache).

A public archive of tournament results as JSON, covering MTGO (top 32 and 5-0 league lists),
melee.gg and topdeck.gg events. It stopped updating in mid 2025, so it's history rather than
the current metagame, but it needs no API key and has tens of thousands of real decklists.
The repository has no licence file: we use it locally for analysis and don't republish it.

Each file is a "CacheItem":
  Tournament: {Date, Name, Uri}
  Decks:      [{Player, Result, Mainboard: [{Count, CardName}], Sideboard: [...]}]
  Standings:  [{Rank, Player, Wins, Losses, Draws, ...}]          (may be empty)
  Rounds:     [{RoundName, Matches: [{Player1, Player2, Result: "2-1-0"}]}]  (may be empty)
We convert it to the TopDeck-like shape import_tournament() reads, so both sources share
one importer.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import stat
import subprocess
from collections.abc import Iterator
from pathlib import Path

from rhysticdb.decks.formats import FORMATS
from rhysticdb.meta.importer import ImportStats, import_tournament

REPO_URL = "https://github.com/Badaro/MTGODecklistCache.git"
SITES = ("mtgo.com_limited_data", "melee.gg", "topdeck.gg")  # mid 2024 to mid 2025, ~330 MB
OLD_MTGO = "mtgo.com"  # MTGO 2020 to June 2024: much more data (~1 GB on disk), opt-in
DATE_IN_PATH = re.compile(r"(\d{4})/(\d{2})/(\d{2})/[^/]+\.json$")
RESULT_RE = re.compile(r"^\s*(\d+)-(\d+)(?:-(\d+))?\s*$")
# Words that would otherwise make a name look like a format ("premodern" contains "modern").
FORMAT_ORDER = sorted(FORMATS, key=len, reverse=True)


def format_of(path: Path, name: str = "") -> str | None:
    """Our format key from the file name or tournament name, e.g. modern-challenge-32-..."""
    words = set(re.split(r"[^a-z]+", f"{path.stem} {name}".lower()))
    if "oldschool" in words or {"old", "school"} <= words:
        return "oldschool"
    for fmt in FORMAT_ORDER:
        if fmt in words:
            return fmt
    return None


def _board(cards: list | None) -> dict:
    out: dict[str, dict] = {}
    for c in cards or []:
        name, count = c.get("CardName"), c.get("Count")
        if name and count:
            out[name] = {"count": out.get(name, {}).get("count", 0) + int(count)}
    return out


def _round_label(name) -> tuple[str, bool]:
    text = str(name or "").strip()
    m = re.fullmatch(r"(?:round\s*)?(\d+)", text, re.I)
    return (m.group(1), False) if m else (text or "?", True)


def to_tournament(item: dict, source_id: str, fmt: str) -> dict:
    """CacheItem -> the dict import_tournament() expects."""
    t = item.get("Tournament") or {}
    decks = {d.get("Player"): d for d in item.get("Decks") or [] if d.get("Player")}
    standings = []
    seen = set()
    for s in sorted(item.get("Standings") or [], key=lambda s: s.get("Rank") or 10**6):
        player = s.get("Player")
        if not player:
            continue
        seen.add(player)
        entry = {"id": player, "name": player, "standing": s.get("Rank"), "wins": s.get("Wins"),
                 "losses": s.get("Losses"), "draws": s.get("Draws")}  # fmt: skip
        if player in decks:
            d = decks[player]
            entry["deckObj"] = {"Mainboard": _board(d.get("Mainboard")),
                                "Sideboard": _board(d.get("Sideboard"))}  # fmt: skip
        standings.append(entry)
    for player, d in decks.items():  # decks without standings (e.g. MTGO 5-0 league lists)
        if player not in seen:
            standings.append({"id": player, "name": player, "standing": None,
                              "deckObj": {"Mainboard": _board(d.get("Mainboard")),
                                          "Sideboard": _board(d.get("Sideboard"))}})  # fmt: skip

    rounds = []
    for r in item.get("Rounds") or []:
        label, _ = _round_label(r.get("RoundName"))
        tables = []
        for n, m in enumerate(r.get("Matches") or [], start=1):
            a, b = m.get("Player1"), m.get("Player2")
            res = RESULT_RE.match(str(m.get("Result") or ""))
            if not a or not b or not res:
                continue  # byes and unreadable results
            wa, wb = int(res.group(1)), int(res.group(2))
            winner = a if wa > wb else b if wb > wa else "Draw"
            tables.append({"table": n, "players": [{"id": a, "name": a}, {"id": b, "name": b}],
                           "winner": winner, "winner_id": winner, "status": "Completed",
                           "winner_games": max(wa, wb), "loser_games": min(wa, wb)})  # fmt: skip
        rounds.append({"round": label, "tables": tables})

    date = (t.get("Date") or "")[:10]
    return {
        "TID": source_id,
        "tournamentName": t.get("Name"),
        "startDate": date,
        "format": fmt,
        "standings": standings,
        "rounds": rounds,
    }


def iter_files(
    root: Path, fmt: str, since: str | None = None, sites: tuple[str, ...] = SITES
) -> Iterator[Path]:
    """Tournament files of one format, oldest first, optionally from a date (YYYY-MM-DD)."""
    for site in sites:
        base = root / "Tournaments" / site
        if not base.is_dir():
            continue
        for path in sorted(base.rglob("*.json")):
            m = DATE_IN_PATH.search(path.as_posix())
            if since and m and "-".join(m.groups()) < since:
                continue
            if format_of(path) == fmt:
                yield path


def import_file(
    conn: sqlite3.Connection,
    path: Path,
    root: Path,
    fmt: str | None = None,
    names: dict | None = None,
) -> ImportStats:
    item = json.loads(path.read_text(encoding="utf-8"))
    fmt = fmt or format_of(path, (item.get("Tournament") or {}).get("Name", ""))
    if fmt is None:
        stats = ImportStats()
        stats.skipped_events += 1
        return stats
    source_id = path.relative_to(root).as_posix()
    tournament = to_tournament(item, source_id, fmt)
    return import_tournament(conn, tournament, source="mtgodecklistcache", name_cache=names)


# Download ----------------------------------------------------------------------


def _remove_folder(path: Path) -> None:
    """Delete a folder of ours. Git's files are read-only, which Windows refuses to delete."""

    def make_writable(func, name, _error):
        os.chmod(name, stat.S_IWRITE)
        func(name)

    if path.exists():
        shutil.rmtree(path, onerror=make_writable)


def clear_locks(root: Path) -> None:
    """Remove the lock files git leaves behind when it is stopped halfway."""
    for name in ("index.lock", "info/sparse-checkout.lock", "config.lock", "shallow.lock"):
        (root / ".git" / name).unlink(missing_ok=True)


def download(root: Path, fmt: str, sites: tuple[str, ...] = SITES) -> None:
    """Sparse git clone with only this format's files (a few thousand small JSON files),
    or add the format to an existing sparse clone. Needs git on the PATH."""
    if shutil.which("git") is None:
        raise RuntimeError("git is needed to download the archive")
    patterns = [f"/Tournaments/{site}/**/*{fmt}*" for site in sites]
    if not (root / ".git").is_dir():
        # Clone next to it and rename at the end, so a stopped download is never half there.
        part = root.with_name(root.name + ".part")
        _remove_folder(part)
        part.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [
                "git",
                "clone",
                "--depth",
                "1",
                "--filter=blob:none",
                "--no-checkout",
                REPO_URL,
                str(part),
            ],
            check=True,
        )
        # Some archive paths are long; Windows git needs this to check them out.
        subprocess.run(["git", "-C", str(part), "config", "core.longpaths", "true"], check=True)
        subprocess.run(["git", "-C", str(part), "sparse-checkout", "init", "--no-cone"], check=True)
        part.rename(root)
        current = []
    else:
        out = subprocess.run(["git", "-C", str(root), "sparse-checkout", "list"],
                             check=True, capture_output=True, text=True)  # fmt: skip
        current = [line for line in out.stdout.splitlines() if line.strip()]
    wanted = sorted(set(current) | set(patterns))
    subprocess.run(
        ["git", "-C", str(root), "sparse-checkout", "set", "--no-cone", *wanted], check=True
    )
    subprocess.run(["git", "-C", str(root), "checkout"], check=True, capture_output=True)
