#!/usr/bin/env python3
"""Download everything the meta features need, for Modern and Pioneer, in one go.

Run it from anywhere inside the repository (you need Python 3.10+ and uv installed):

    python scripts/download_meta.py

What it does, in order (each step is safe to run again):

1. Installs the Python dependencies (`uv sync`).
2. Downloads Scryfall's card database and card tags, then loads them into data/rhysticdb.sqlite.
   With --printings it also downloads every English printing with prices (about 80 MB more), so
   decks can use any printing and show what they cost.
3. Imports the tournament decklists from the MTGODecklistCache archive (July 2024 to June 2025).
4. Imports recent tournaments from TopDeck.gg, if you have an API key in backend/.env.
5. Groups each format's decklists into archetypes (needed for the Meta pages and Suggestions).

The first run takes about 10 to 15 minutes. Options: --formats, --since, --topdeck-days,
--printings, --skip-cards, --skip-topdeck (see --help). Scryfall updates prices daily; to
refresh only them, run from backend/: `uv run rhysticdb bulk download default_cards` and then
`uv run rhysticdb cards import` (about a minute).
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
FORMATS = ("modern", "pioneer")


def run(title: str, *args: str) -> None:
    """Run one command in backend/ and stop the script if it fails."""
    print(f"\n=== {title}\n> {' '.join(args)}", flush=True)
    start = time.monotonic()
    result = subprocess.run(args, cwd=BACKEND)
    if result.returncode != 0:
        sys.exit(f"\nStopped: '{title}' failed (exit code {result.returncode}).")
    print(f"({time.monotonic() - start:.0f} s)", flush=True)


def has_topdeck_key() -> bool:
    """True if a TopDeck key is set, without ever printing it."""
    if os.environ.get("RHYSTICDB_TOPDECK_API_KEY"):
        return True
    env = BACKEND / ".env"
    if not env.exists():
        return False
    for line in env.read_text(encoding="utf-8").splitlines():
        name, _, value = line.partition("=")
        if name.strip() == "RHYSTICDB_TOPDECK_API_KEY" and value.strip().strip("\"'"):
            return True
    return False


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument(
        "--formats",
        nargs="+",
        default=list(FORMATS),
        choices=FORMATS,
        help="formats to download (default: modern pioneer)",
    )
    parser.add_argument(
        "--since",
        default="2024-07-01",
        help="oldest archive tournaments to import, YYYY-MM-DD (default 2024-07-01)",
    )
    parser.add_argument(
        "--topdeck-days",
        type=int,
        default=90,
        help="how many days of TopDeck.gg events to import (default 90)",
    )
    parser.add_argument(
        "--skip-cards", action="store_true", help="don't refresh the Scryfall card database"
    )
    parser.add_argument("--skip-topdeck", action="store_true", help="don't import from TopDeck.gg")
    parser.add_argument(
        "--printings",
        action="store_true",
        help="also download every printing with prices (about 80 MB more), to choose printings",
    )
    args = parser.parse_args()

    for tool in ("uv", "git"):
        if shutil.which(tool) is None:
            sys.exit(f"'{tool}' was not found. Install it first (see README.md, Getting started).")

    meta = ("uv", "run", "python", "-m", "rhysticdb.meta")
    run("Installing Python dependencies", "uv", "sync")
    if not args.skip_cards:
        run(
            "Downloading Scryfall cards",
            "uv",
            "run",
            "rhysticdb",
            "bulk",
            "download",
            "oracle_cards",
        )
        run(
            "Downloading Scryfall card tags",
            "uv",
            "run",
            "rhysticdb",
            "bulk",
            "download",
            "oracle_tags",
        )
        if args.printings:
            run(
                "Downloading every printing with prices",
                "uv",
                "run",
                "rhysticdb",
                "bulk",
                "download",
                "default_cards",
            )
        run("Loading cards into the database", "uv", "run", "rhysticdb", "cards", "import")

    topdeck = not args.skip_topdeck and has_topdeck_key()
    if not args.skip_topdeck and not topdeck:
        print(
            "\nNo TopDeck.gg key in backend/.env, so only the archive is imported "
            "(see .env.example to add one)."
        )
    for fmt in args.formats:
        run(
            f"Importing {fmt} decklists from the archive",
            *meta,
            "import-archive",
            "--format",
            fmt,
            "--since",
            args.since,
        )
        if topdeck:
            run(
                f"Importing recent {fmt} events from TopDeck.gg",
                *meta,
                "import-topdeck",
                "--format",
                fmt,
                "--days",
                str(args.topdeck_days),
            )
        run(f"Finding {fmt} archetypes", *meta, "archetypes", "--format", fmt, "--show", "10")

    run("Done. What is in the database now", *meta, "status")
    print("\nStart the app with: cd backend, then uv run uvicorn rhysticdb.main:app")
    return 0


if __name__ == "__main__":
    sys.exit(main())
