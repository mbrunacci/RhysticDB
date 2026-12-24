"""What can be downloaded, what we have of it, and the steps that fetch it."""

from __future__ import annotations

import os
import shutil
import sqlite3
from pathlib import Path

from rhysticdb.cards import printings, repo, tags
from rhysticdb.config import MetaSettings, settings
from rhysticdb.decks.formats import FORMATS
from rhysticdb.downloads.jobs import JobManager, Step
from rhysticdb.meta.topdeck import TOPDECK_FORMATS
from rhysticdb.scryfall.bulk import BulkDataManager

ARCHIVE, RECENT = "mtgodecklistcache", "topdeck"
# The formats the archive has files for (checked 2026-12-24; it no longer changes).
ARCHIVE_FORMATS = ("modern", "pioneer", "standard", "legacy", "vintage", "pauper")
META_FORMATS = (*ARCHIVE_FORMATS, *(f for f in TOPDECK_FORMATS if f not in ARCHIVE_FORMATS))

SCRYFALL = {
    "oracle_cards": {
        "name": "Cards",
        "about": "Every card with its rules text and legality. Everything else needs this.",
        "part": "cards",
        "status": repo.status,
    },
    "oracle_tags": {
        "name": "Card tags",
        "about": "What each card does (Scryfall Tagger). Used by the Tags and Suggestions tabs.",
        "part": "tags",
        "status": tags.status,
    },
    "default_cards": {
        "name": "Printings and prices",
        "about": "Every English printing with that day's prices. Optional: lets you choose "
        "printings and see what a deck costs.",
        "part": "printings",
        "status": printings.status,
    },
}


class NotPossible(ValueError):
    """The request can't run now; the message says what is missing."""


# What we have --------------------------------------------------------------------


def scryfall_status(conn: sqlite3.Connection) -> list[dict]:
    files = {s.bulk_type: s.bytes_on_disk for s in BulkDataManager().local_status()}
    out = []
    for item, info in SCRYFALL.items():
        st = info["status"](conn)
        out.append(
            {
                "item": item,
                "name": info["name"],
                "about": info["about"],
                "count": st["count"],
                "source_updated_at": st["source_updated_at"] if st["count"] else None,
                "bytes": files.get(item, 0),
            }
        )
    return out


def meta_status(conn: sqlite3.Connection) -> list[dict]:
    """Per format: archive results, recent results, and the archetypes found in them."""
    data: dict[tuple[str, str], dict] = {}
    for r in conn.execute(
        """SELECT format, source, COUNT(*) AS events, MIN(start_date) AS first,
                  MAX(start_date) AS last, MAX(imported_at) AS imported_at
           FROM meta_events GROUP BY format, source"""
    ):
        data[r["format"], r["source"]] = {**dict(r), "lists": 0}
    for r in conn.execute(
        """SELECT e.format, e.source, SUM(d.has_list) AS lists
           FROM meta_decks d JOIN meta_events e ON e.id = d.event_id
           GROUP BY e.format, e.source"""
    ):
        data[r["format"], r["source"]]["lists"] = r["lists"] or 0
    models = {
        r["format"]: dict(r)
        for r in conn.execute(
            """SELECT m.format, m.built_at, m.decks, COUNT(a.id) AS count
               FROM meta_archetype_models m LEFT JOIN meta_archetypes a ON a.format = m.format
               GROUP BY m.format"""
        )
    }
    formats = list(META_FORMATS) + sorted({f for f, _ in data} - set(META_FORMATS))
    out = []
    for fmt in formats:
        archive, recent, model = data.get((fmt, ARCHIVE)), data.get((fmt, RECENT)), models.get(fmt)
        newest = max((d["imported_at"] for d in (archive, recent) if d), default="")
        out.append(
            {
                "format": fmt,
                "name": FORMATS.get(fmt, fmt),
                "archive": archive,
                "recent": recent,
                "archetypes": model,
                # Imported after the archetypes were built, so the new decks have none yet.
                "archetypes_outdated": bool(model and model["built_at"][:19] < newest[:19]),
                "lists": sum(d["lists"] for d in (archive, recent) if d),
                "in_archive": fmt in ARCHIVE_FORMATS,
                "in_recent": fmt in TOPDECK_FORMATS,
            }
        )
    return out


def has_topdeck_key() -> bool:
    return bool(MetaSettings().topdeck_api_key)


def status(conn: sqlite3.Connection) -> dict:
    return {
        "scryfall": scryfall_status(conn),
        "formats": meta_status(conn),
        "topdeck_key": has_topdeck_key(),
        "git": shutil.which("git") is not None,
    }


def _size(path: Path) -> int:
    """Bytes in a folder (or file), 0 if it isn't there."""
    if path.is_file():
        return path.stat().st_size
    total = 0
    folders = [path] if path.is_dir() else []
    while folders:
        with os.scandir(folders.pop()) as entries:
            for e in entries:
                if e.is_dir(follow_symlinks=False):
                    folders.append(e.path)
                else:
                    total += e.stat(follow_symlinks=False).st_size
    return total


def storage(db_path: Path) -> dict:
    data = settings.data_dir
    return {
        "folder": str(data),
        "database": sum(_size(Path(f"{db_path}{end}")) for end in ("", "-wal")),
        "scryfall": _size(data / "scryfall"),
        "archive": _size(data / "MTGODecklistCache"),
        "free": shutil.disk_usage(db_path.parent).free,
    }


# Fetching more ---------------------------------------------------------------------


def _archetype_step(fmt: str) -> Step:
    # Optional: with only a few decklists there is nothing to group, which isn't an error.
    return Step(
        "Finding archetypes",
        ["rhysticdb.meta", "archetypes", "--format", fmt, "--show", "10"],
        optional=True,
    )


def _need_cards(conn: sqlite3.Connection, jobs: JobManager) -> None:
    if not repo.status(conn)["count"] and not jobs.pending("scryfall:oracle_cards"):
        raise NotPossible("Download the cards first: everything else refers to them.")


def add_scryfall(conn, jobs: JobManager, item: str, only_newer: bool = False) -> int:
    if item not in SCRYFALL:
        raise NotPossible(f"Unknown download {item!r}")
    if item != "oracle_cards":
        _need_cards(conn, jobs)
    info = SCRYFALL[item]
    load = ["rhysticdb.cli", "cards", "import", "--only", info["part"]]
    steps = [
        Step("Downloading from Scryfall", ["rhysticdb.cli", "bulk", "download", item]),
        Step("Loading into the database", load + (["--if-newer"] if only_newer else [])),
    ]
    return jobs.submit(f"scryfall:{item}", info["name"], steps).id


def add_archive(conn, jobs: JobManager, fmt: str, older: bool = False) -> int:
    if fmt not in ARCHIVE_FORMATS:
        raise NotPossible(f"The archive has no {FORMATS.get(fmt, fmt)} tournaments")
    if shutil.which("git") is None:
        raise NotPossible("The archive is downloaded with git, which isn't installed.")
    _need_cards(conn, jobs)
    args = ["rhysticdb.meta", "import-archive", "--format", fmt]
    args += ["--since", "2020-01-01", "--old-mtgo"] if older else []
    title = f"{FORMATS[fmt]} archive" + (" with older MTGO results" if older else "")
    steps = [Step("Downloading and importing tournaments", args), _archetype_step(fmt)]
    return jobs.submit(f"archive:{fmt}", title, steps).id


def add_recent(conn, jobs: JobManager, fmt: str, days: int = 90) -> int:
    if fmt not in TOPDECK_FORMATS:
        raise NotPossible(f"TopDeck.gg has no {FORMATS.get(fmt, fmt)} tournaments")
    if not has_topdeck_key():
        raise NotPossible("Recent tournaments need a TopDeck.gg key in backend/.env.")
    _need_cards(conn, jobs)
    args = ["rhysticdb.meta", "import-topdeck", "--format", fmt, "--days", str(days)]
    steps = [Step(f"Importing the last {days} days", args), _archetype_step(fmt)]
    return jobs.submit(f"recent:{fmt}", f"{FORMATS[fmt]} recent tournaments", steps).id


def add_archetypes(conn, jobs: JobManager, fmt: str) -> int:
    if not conn.execute("SELECT 1 FROM meta_events WHERE format = ? LIMIT 1", (fmt,)).fetchone():
        raise NotPossible(f"No {FORMATS.get(fmt, fmt)} tournaments to group yet")
    step = _archetype_step(fmt)
    step.optional = False
    return jobs.submit(f"archetypes:{fmt}", f"{FORMATS[fmt]} archetypes", [step]).id


def add_updates(conn, jobs: JobManager, days: int = 90) -> list[int]:
    """Refresh everything we already have. The archive is left out: it no longer changes."""
    ids = [
        add_scryfall(conn, jobs, s["item"], only_newer=True)
        for s in scryfall_status(conn)
        if s["count"]
    ]
    if has_topdeck_key():
        for f in meta_status(conn):
            if f["recent"]:
                ids.append(add_recent(conn, jobs, f["format"], days))
    if not ids:
        raise NotPossible("Nothing to update yet: download something first.")
    return ids
