"""Offline bulk features: status and clean. No network involved."""

import gzip
import json
from datetime import datetime, timedelta, timezone

import pytest

from rhysticdb.cli import _age, bulk_clean, bulk_status
from rhysticdb.scryfall.bulk import BulkDataManager

UPDATED = "2026-12-08T10:02:03.576+00:00"


@pytest.fixture
def mgr(tmp_path):
    return BulkDataManager(data_dir=tmp_path)  # no client: must work offline


def fake_download(mgr, bulk_type, records=2):
    mgr.dir.mkdir(parents=True, exist_ok=True)
    data = mgr.dir / f"{bulk_type}.jsonl.gz"
    data.write_bytes(gzip.compress(b'{"name": "x"}\n' * records))
    mgr.meta_path(bulk_type).write_text(
        json.dumps(
            {
                "type": bulk_type,
                "updated_at": UPDATED,
                "filename": data.name,
                "format": "jsonl.gz",
                "bytes": data.stat().st_size,
                "records": records,
            }
        )
    )
    return data


def test_status_empty(mgr, capsys):
    assert mgr.local_status() == []
    bulk_status(mgr)
    assert "No bulk data" in capsys.readouterr().out


def test_status_lists_downloads(mgr, capsys):
    fake_download(mgr, "oracle_cards", records=3)
    fake_download(mgr, "rulings")
    statuses = {s.bulk_type: s for s in mgr.local_status()}
    assert set(statuses) == {"oracle_cards", "rulings"}
    assert statuses["oracle_cards"].problems == []
    assert statuses["oracle_cards"].bytes_on_disk > 0

    bulk_status(mgr)
    out = capsys.readouterr().out
    assert "oracle_cards" in out and "2026-12-08 10:02" in out and "ok" in out


def test_status_flags_problems(mgr):
    data = fake_download(mgr, "oracle_cards")
    data.unlink()  # metadata says we have it, but the file is gone
    (mgr.dir / "rulings.jsonl.gz").write_bytes(b"x")  # file without metadata
    (mgr.dir / "default_cards.part").write_bytes(b"x")  # interrupted download
    problems = {s.bulk_type: s.problems for s in mgr.local_status()}
    assert problems["oracle_cards"] == ["data file missing"]
    assert problems["rulings"] == ["data file without metadata"]
    assert problems["default_cards"] == ["leftover from an interrupted download"]


def test_unrelated_files_are_never_touched(mgr):
    fake_download(mgr, "oracle_cards")
    notes = mgr.dir / "my_notes.txt"
    notes.write_text("keep me")
    (mgr.dir / "subfolder").mkdir()
    mgr.clean()
    assert notes.exists() and (mgr.dir / "subfolder").is_dir()
    assert mgr.local_status() == []


def test_clean_one_type(mgr):
    fake_download(mgr, "oracle_cards")
    fake_download(mgr, "rulings")
    (mgr.dir / "oracle_cards.part").write_bytes(b"x")
    deleted = {p.name for p in mgr.clean("oracle_cards")}
    assert deleted == {"oracle_cards.jsonl.gz", "oracle_cards.meta.json", "oracle_cards.part"}
    assert [s.bulk_type for s in mgr.local_status()] == ["rulings"]


def test_cli_clean_asks_and_respects_no(mgr, capsys):
    fake_download(mgr, "oracle_cards")
    assert bulk_clean("oracle_cards", yes=False, mgr=mgr, confirm=lambda _: "n") == 1
    assert mgr.path("oracle_cards") is not None
    assert "nothing deleted" in capsys.readouterr().out


def test_cli_clean_yes(mgr):
    fake_download(mgr, "oracle_cards")
    assert bulk_clean("oracle_cards", yes=False, mgr=mgr, confirm=lambda _: "y") == 0
    assert mgr.path("oracle_cards") is None
    fake_download(mgr, "rulings")
    assert bulk_clean(None, yes=True, mgr=mgr) == 0
    assert mgr.local_status() == []


def test_cli_clean_nothing_to_do(mgr, capsys):
    assert bulk_clean("oracle_cards", yes=True, mgr=mgr) == 0
    assert "Nothing to delete" in capsys.readouterr().out


def test_age_formatting():
    now = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
    assert _age((now - timedelta(days=2, hours=3)).isoformat(), now) == "2 days"
    assert _age((now - timedelta(hours=1, minutes=5)).isoformat(), now) == "1 hour"
    assert _age((now - timedelta(seconds=20)).isoformat(), now) == "just now"
    assert _age("garbage", now) == "?"
    assert _age(UPDATED, now) == "2 days"


def _write_bulk(mgr, bulk_type, records):
    mgr.dir.mkdir(parents=True, exist_ok=True)
    data = mgr.dir / f"{bulk_type}.jsonl.gz"
    data.write_bytes(gzip.compress("\n".join(json.dumps(r) for r in records).encode()))
    mgr.meta_path(bulk_type).write_text(
        json.dumps({"type": bulk_type, "updated_at": UPDATED, "filename": data.name, "bytes": 1})
    )


def test_cards_import_command_with_and_without_tags(mgr, tmp_path, capsys):
    from rhysticdb import db
    from rhysticdb.cards import repo, tags
    from rhysticdb.cli import cards_import

    from .fake_cards import ALL, TAGS

    db_path = tmp_path / "x.sqlite"
    assert cards_import(mgr, db_path) == 1  # nothing downloaded yet
    _write_bulk(mgr, "oracle_cards", ALL)
    assert cards_import(mgr, db_path) == 0
    assert "Tip: for the deck tag breakdown" in capsys.readouterr().out

    _write_bulk(mgr, "oracle_tags", TAGS)
    assert cards_import(mgr, db_path) == 0
    assert "Imported 18 tags" in capsys.readouterr().out
    conn = db.connect(db_path)
    assert repo.status(conn)["count"] == 9 and tags.status(conn)["count"] == 18
    conn.close()
