"""Download and keep Scryfall bulk data files up to date.

Scryfall publishes its whole database as daily files (https://scryfall.com/docs/api/bulk-data).
This is the right way to get many cards: one cheap index request plus a download from
data.scryfall.io, instead of thousands of API calls.

Formats: as of December 2026 the live API offers gzip-compressed JSON Lines
(`jsonl_download_uri`, one card object per line). Older responses offered a single JSON
array (`download_uri`). We support both and store whatever we get, unmodified:

    <data_dir>/scryfall/oracle_cards.jsonl.gz   (or .json for the legacy format)
    <data_dir>/scryfall/oracle_cards.meta.json  what we downloaded and when

The compressed file is small (oracle_cards is ~25 MB) and DuckDB can read it directly:
    SELECT * FROM read_json('data/scryfall/oracle_cards.jsonl.gz')

A file is only re-downloaded when Scryfall's `updated_at` changed (they update daily),
unless force=True. Gameplay data changes rarely, so refreshing weekly or after a set
release is plenty for us.
"""

from __future__ import annotations

import gzip
import json
import os
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from rhysticdb.config import settings
from rhysticdb.scryfall.client import ScryfallClient

#   oracle_cards   one object per unique card (best for gameplay analysis)
#   unique_artwork one object per unique artwork
#   default_cards  every printing, English or only language
#   all_cards      every printing in every language (big)
#   rulings        all rulings, joined by oracle_id
#   oracle_tags    community gameplay tags from Scryfall Tagger (handy for synergy work)
#   art_tags       community illustration tags from Scryfall Tagger
KNOWN_TYPES = (
    "oracle_cards",
    "unique_artwork",
    "default_cards",
    "all_cards",
    "rulings",
    "oracle_tags",
    "art_tags",
)

# Preferred first. Each format maps to the file suffix we store it under.
URL_FIELDS = ("jsonl_download_uri", "download_uri")
SUFFIXES = {"jsonl.gz": ".jsonl.gz", "jsonl": ".jsonl", "json": ".json"}
META_SUFFIX = ".meta.json"
PART_SUFFIX = ".part"
# Longest first so "x.meta.json" is not mistaken for data file "x" + ".json".
_ALL_SUFFIXES = (META_SUFFIX, ".jsonl.gz", ".jsonl", ".json", PART_SUFFIX)


@dataclass
class LocalStatus:
    """What we have on disk for one bulk type. Built without any network access."""

    bulk_type: str
    path: Path | None  # the data file, if present
    meta: dict | None
    files: list[Path]  # every file belonging to this type (data, meta, leftovers)

    @property
    def bytes_on_disk(self) -> int:
        return sum(f.stat().st_size for f in self.files if f.exists())

    @property
    def problems(self) -> list[str]:
        out = []
        if self.meta and self.path is None:
            out.append("data file missing")
        data_files = [
            f
            for f in self.files
            if f.name.endswith(tuple(SUFFIXES.values())) and not f.name.endswith(META_SUFFIX)
        ]
        if self.meta is None and data_files:
            out.append("data file without metadata")
        if any(f.name.endswith(PART_SUFFIX) for f in self.files):
            out.append("leftover from an interrupted download")
        return out


@dataclass
class DownloadResult:
    bulk_type: str
    path: Path
    updated_at: str
    downloaded: bool  # False if the local copy was already current
    bytes: int
    records: int | None = None


def remote_size(info: dict) -> int | None:
    """Size in bytes as reported by Scryfall (compressed if the file is compressed)."""
    return info.get("compressed_size") or info.get("size")


def download_url(info: dict) -> str:
    for field in URL_FIELDS:
        if info.get(field):
            return info[field]
    raise ValueError(
        f"Scryfall bulk entry {info.get('type')!r} has no download URL. "
        f"Fields received: {', '.join(sorted(info))}. The API format may have changed again."
    )


class BulkDataManager:
    def __init__(self, client: ScryfallClient | None = None, data_dir: Path | None = None):
        # client is only needed for index()/download(); status/clean/load work offline.
        self.client = client
        self.dir = (data_dir or settings.data_dir) / "scryfall"
        self.expected_bytes: int | None = None  # size of the file being downloaded

    def meta_path(self, bulk_type: str) -> Path:
        return self.dir / f"{bulk_type}{META_SUFFIX}"

    def local_meta(self, bulk_type: str) -> dict | None:
        try:
            return json.loads(self.meta_path(bulk_type).read_text(encoding="utf-8"))
        except (FileNotFoundError, json.JSONDecodeError):
            return None

    def path(self, bulk_type: str) -> Path | None:
        """Path of the downloaded file, or None if we don't have one."""
        meta = self.local_meta(bulk_type)
        if meta and (p := self.dir / meta.get("filename", "")).is_file():
            return p
        return None

    # Offline: local status and cleanup ---------------------------------------

    def _files_by_type(self) -> dict[str, list[Path]]:
        """Group the files we manage in the folder by bulk type. Unrelated files are ignored."""
        groups: dict[str, list[Path]] = {}
        if not self.dir.is_dir():
            return groups
        for f in sorted(self.dir.iterdir()):
            if not f.is_file():
                continue
            for suffix in _ALL_SUFFIXES:
                if f.name.endswith(suffix) and len(f.name) > len(suffix):
                    groups.setdefault(f.name[: -len(suffix)], []).append(f)
                    break
        return groups

    def local_status(self) -> list[LocalStatus]:
        return [
            LocalStatus(t, self.path(t), self.local_meta(t), files)
            for t, files in self._files_by_type().items()
        ]

    def files_for(self, bulk_type: str | None = None) -> list[Path]:
        """Files `clean` would delete: one type, or every bulk type when bulk_type is None."""
        groups = self._files_by_type()
        if bulk_type is None:
            return [f for files in groups.values() for f in files]
        return groups.get(bulk_type, [])

    def clean(self, bulk_type: str | None = None) -> list[Path]:
        """Delete downloaded data, metadata and leftovers. Returns the deleted paths."""
        deleted = []
        for f in self.files_for(bulk_type):
            f.unlink(missing_ok=True)
            deleted.append(f)
        return deleted

    # Online: talk to Scryfall --------------------------------------------------

    def _require_client(self) -> ScryfallClient:
        if self.client is None:
            raise RuntimeError("This operation needs a ScryfallClient")
        return self.client

    async def index(self) -> list[dict]:
        return await self._require_client().bulk_data_index()

    async def remote_info(self, bulk_type: str) -> dict:
        items = await self.index()
        for item in items:
            if item.get("type") == bulk_type:
                return item
        available = ", ".join(i.get("type", "?") for i in items)
        raise ValueError(f"Unknown bulk data type {bulk_type!r}. Available: {available}")

    async def download(
        self,
        bulk_type: str,
        force: bool = False,
        progress: Callable[[int], None] | None = None,
    ) -> DownloadResult:
        info = await self.remote_info(bulk_type)
        url = download_url(info)
        meta = self.local_meta(bulk_type)
        existing = self.path(bulk_type)

        if existing and not force and meta.get("updated_at") == info["updated_at"]:
            return DownloadResult(
                bulk_type, existing, info["updated_at"], False, meta["bytes"], meta.get("records")
            )

        self.dir.mkdir(parents=True, exist_ok=True)
        self.expected_bytes = remote_size(info)
        tmp = self.dir / f"{bulk_type}{PART_SUFFIX}"
        try:
            # raw=True: keep the .gz file compressed on disk exactly as served.
            client = self._require_client()
            written = await client.download(url, tmp, progress=progress, raw=True)
            fmt = detect_format(tmp)
            records = count_records(tmp, fmt)  # also verifies the whole file decodes
            target = self.dir / f"{bulk_type}{SUFFIXES[fmt]}"
            os.replace(tmp, target)  # atomic: never leaves a half-written file in place
        finally:
            if tmp.exists():
                tmp.unlink()

        # If the format changed since last time, drop the old file.
        if existing and existing != target and existing.exists():
            existing.unlink()

        self.meta_path(bulk_type).write_text(
            json.dumps(
                {
                    "type": bulk_type,
                    "updated_at": info["updated_at"],
                    "download_uri": url,
                    "filename": target.name,
                    "format": fmt,
                    "downloaded_at": datetime.now(timezone.utc).isoformat(),
                    "bytes": written,
                    "records": records,
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        return DownloadResult(bulk_type, target, info["updated_at"], True, written, records)

    def iter_records(self, bulk_type: str = "oracle_cards") -> Iterator[dict[str, Any]]:
        """Stream records one at a time (low memory, works for every file size)."""
        path = self.path(bulk_type)
        if path is None:
            raise FileNotFoundError(
                f"No local {bulk_type} file. Run: uv run rhysticdb bulk download {bulk_type}"
            )
        yield from iter_file(path, detect_format(path))

    def load(self, bulk_type: str = "oracle_cards") -> list[dict[str, Any]]:
        """Load everything into a list. Fine for oracle_cards; avoid for all_cards."""
        return list(self.iter_records(bulk_type))


def detect_format(path: Path) -> str:
    with open(path, "rb") as f:
        head = f.read(64)
    if head[:2] == b"\x1f\x8b":
        return "jsonl.gz"
    stripped = head.lstrip()
    if stripped.startswith(b"{"):
        return "jsonl"
    if stripped.startswith(b"["):
        return "json"
    raise ValueError(f"Downloaded file is not JSON, JSONL or gzip: {head[:40]!r}")


def iter_file(path: Path, fmt: str) -> Iterator[dict[str, Any]]:
    if fmt == "json":
        with open(path, encoding="utf-8") as f:
            yield from json.load(f)
        return
    opener = gzip.open if fmt == "jsonl.gz" else open
    with opener(path, "rt", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def count_records(path: Path, fmt: str) -> int:
    """Decode the whole file once. Raises if it is truncated or corrupt."""
    try:
        return sum(1 for _ in iter_file(path, fmt))
    except (OSError, EOFError, json.JSONDecodeError) as e:
        raise ValueError(f"Downloaded file is corrupt or incomplete: {e}") from e
