import subprocess
import sys
import time

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from rhysticdb import db
from rhysticdb.cards.repo import import_cards
from rhysticdb.cli import cards_import
from rhysticdb.config import settings
from rhysticdb.downloads import catalog
from rhysticdb.downloads.jobs import JobManager, Step, parse_progress
from rhysticdb.main import app
from rhysticdb.meta import decklistcache
from rhysticdb.meta.importer import import_tournament
from rhysticdb.meta.schema import init_meta

from .fake_cards import ALL
from .test_bulk_local import mgr  # noqa: F401  (fixture)
from .test_model import BURN, TEMPO, legacy_event


def script(code):
    """A step that runs a bit of Python instead of a real download."""
    return Step("Test step", [code])


@pytest.fixture
def jobs(tmp_path):
    finished = []
    m = JobManager(
        tmp_path / "x.sqlite",
        on_finished=finished.append,
        command=lambda s: [sys.executable, "-u", "-c", s.args[0]],
    )
    m.finished = finished
    yield m
    m.shutdown()


def until(check, seconds=15):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return
        time.sleep(0.02)
    raise AssertionError("timed out")


# Jobs ------------------------------------------------------------------------


def test_parse_progress():
    assert parse_progress("  400/1600 files, 12 decklists") == 0.25
    assert parse_progress("a to b: 3 tournaments (so far 1, 2 matches), 3/12 requests") == 0.25
    assert parse_progress("downloaded 500.0 KB of 5.0 MB") == 0.1
    assert parse_progress("downloaded 5 MB of ?") is None
    assert parse_progress("Imported 35,420 cards") is None


def test_steps_run_in_order_and_keep_a_log(jobs):
    env = "import os; print(os.environ['RHYSTICDB_DB_PATH'])"
    progress = "print('start'); [print(f'{i}/4 files') for i in range(1, 5)]; print('end')"
    jobs.submit("a", "A", [script(env), script(progress)])
    jobs.wait()
    (job,) = jobs.list()
    assert job["status"] == "done" and job["step"] == 2
    assert job["log"][0].endswith("x.sqlite")  # the server's database, not the default one
    assert job["log"][1:] == ["start", "4/4 files", "end"]  # progress lines replace each other
    assert [j.key for j in jobs.finished] == ["a"]


def test_failures_stop_a_job_unless_optional(jobs):
    bad = script("import sys; print('No luck'); sys.exit(1)")
    never = script("print('never')")
    jobs.submit("a", "A", [bad, never])
    jobs.submit("b", "B", [Step("x", bad.args, optional=True), script("print('ran')")])
    jobs.wait()
    a, b = jobs.list()
    assert (a["status"], a["note"], a["log"]) == ("failed", "No luck", ["No luck"])
    assert (b["status"], b["note"], b["log"]) == ("done", "No luck", ["No luck", "ran"])


def test_same_download_is_queued_once_and_can_be_cancelled(jobs):
    slow = "import time; print('busy'); time.sleep(60)"
    first = jobs.submit("a", "A", [script(slow), script("print('never')")])
    assert jobs.submit("a", "A", [script(slow)]).id == first.id
    waiting = jobs.submit("b", "B", [script("print('b')")])
    until(lambda: jobs.list()[0]["line"] == "busy")
    assert jobs.pending("a") and jobs.pending("b")
    assert jobs.cancel(waiting.id) and jobs.cancel(first.id)
    jobs.wait()
    assert [j["status"] for j in jobs.list()] == ["cancelled", "cancelled"]
    assert jobs.list()[0]["log"] == ["busy"]
    assert not jobs.cancel(first.id) and not jobs.cancel(99)
    jobs.submit("a", "A", [script("print('again')")])  # the queue still works
    jobs.wait()
    assert jobs.list()[-1]["status"] == "done"


def test_stopping_the_server_stops_downloads(jobs):
    jobs.submit("a", "A", [script("import time; print('busy'); time.sleep(60)")])
    until(lambda: jobs.list()[0]["line"] == "busy")
    proc = jobs._proc
    jobs.shutdown()
    assert proc.poll() is not None
    assert jobs.list()[0]["status"] == "cancelled"
    assert jobs.finished == []  # no point refreshing models of a stopping server


# API -------------------------------------------------------------------------


@pytest.fixture
def submitted(monkeypatch):
    """Records jobs instead of running them."""
    out = []

    class Fake:
        id = 1

    def submit(self, key, title, steps):
        out.append((key, [" ".join(s.args) for s in steps]))
        return Fake

    monkeypatch.setattr(JobManager, "submit", submit)
    return out


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(catalog, "has_topdeck_key", lambda: False)
    with TestClient(app) as c:
        yield c


def fill(**meta):
    conn = db.connect(settings.db_path)
    db.init_db(conn)
    init_meta(conn)
    import_cards(conn, ALL, "2026-12-08T10:00:00+00:00")
    for source, n in meta.items():
        for i in range(n):
            import_tournament(conn, legacy_event(i, [BURN, TEMPO]), source=source)
    conn.close()


def start(client, **body):
    return client.post("/api/downloads/jobs", json=body)


def test_status_of_an_empty_app(client, submitted):
    st = client.get("/api/downloads").json()
    assert [s["count"] for s in st["scryfall"]] == [0, 0, 0]
    assert [f["format"] for f in st["formats"]][:2] == ["modern", "pioneer"]
    assert all(f["archive"] is None and f["recent"] is None for f in st["formats"])
    assert start(client, action="scryfall", item="oracle_cards").status_code == 202
    assert start(client, action="scryfall", item="oracle_tags").status_code == 409  # cards first
    assert start(client, action="archive", format="modern").status_code == 409
    assert start(client, action="update").status_code == 409
    assert [k for k, _ in submitted] == ["scryfall:oracle_cards"]


def test_status_splits_archive_and_recent(client):
    fill(mtgodecklistcache=3, topdeck=1)
    st = client.get("/api/downloads").json()
    legacy = next(f for f in st["formats"] if f["format"] == "legacy")
    assert (legacy["archive"]["events"], legacy["archive"]["lists"]) == (3, 6)
    assert (legacy["recent"]["events"], legacy["recent"]["lists"]) == (1, 2)
    assert legacy["lists"] == 8 and legacy["archetypes"] is None
    conn = db.connect(settings.db_path)
    for built_at, outdated in (("2020-01-01T00:00:00+00:00", True), ("2099-01-01", False)):
        with conn:
            conn.execute("DELETE FROM meta_archetype_models")
            conn.execute(
                "INSERT INTO meta_archetype_models (format, built_at, decks, params, idf) "
                "VALUES ('legacy', ?, 8, '{}', '{}')",
                (built_at,),
            )
        legacy = next(f for f in catalog.meta_status(conn) if f["format"] == "legacy")
        assert legacy["archetypes_outdated"] is outdated
    conn.close()


def test_requests_become_command_line_steps(client, submitted, monkeypatch):
    fill(topdeck=1)
    monkeypatch.setattr(catalog.shutil, "which", lambda _: "git")
    assert start(client, action="archive", format="legacy", older=True).status_code == 202
    assert start(client, action="archive", format="premodern").status_code == 409
    assert start(client, action="recent", format="legacy").status_code == 409  # no key
    monkeypatch.setattr(catalog, "has_topdeck_key", lambda: True)
    assert start(client, action="recent", format="legacy", days=30).status_code == 202
    assert start(client, action="archetypes", format="modern").status_code == 409  # no decks
    assert start(client, action="archetypes", format="legacy").status_code == 202
    assert start(client, action="recent", format="legacy", days=0).status_code == 422
    assert start(client, action="scryfall", item="all_cards").status_code == 409
    assert start(client, action="scryfall").status_code == 400
    find = "rhysticdb.meta archetypes --format legacy --show 10"
    assert submitted == [
        (
            "archive:legacy",
            [
                "rhysticdb.meta import-archive --format legacy --since 2020-01-01 --old-mtgo",
                find,
            ],
        ),
        ("recent:legacy", ["rhysticdb.meta import-topdeck --format legacy --days 30", find]),
        ("archetypes:legacy", [find]),
    ]
    submitted.clear()
    assert start(client, action="update").status_code == 202  # only what we already have
    assert [k for k, _ in submitted] == ["scryfall:oracle_cards", "recent:legacy"]
    assert submitted[0][1][1].endswith("--only cards --if-newer")


@respx.mock
def test_update_check_is_cached(client):
    index = {
        "data": [
            {"type": "oracle_cards", "updated_at": "2026-12-24", "compressed_size": 5},
            {"type": "rulings", "updated_at": "2026-12-24", "size": 1},
        ]
    }
    route = respx.get("https://api.scryfall.com/bulk-data").mock(
        return_value=httpx.Response(200, json=index)
    )
    want = {"oracle_cards": {"updated_at": "2026-12-24", "bytes": 5}}
    assert client.get("/api/downloads/updates").json() == want
    assert client.get("/api/downloads/updates?refresh=true").json() == want
    assert route.call_count == 1


def test_storage_and_jobs(client):
    st = client.get("/api/downloads/storage").json()
    assert st["database"] > 0 and st["archive"] == 0 and st["free"] > 0
    assert client.get("/api/downloads/jobs").json() == []
    assert client.delete("/api/downloads/jobs/5").status_code == 404


# The commands behind it ---------------------------------------------------------


def test_import_only_one_part(mgr, tmp_path, capsys):  # noqa: F811
    db_path = tmp_path / "one.sqlite"
    assert cards_import(mgr, db_path, only="tags") == 1  # not downloaded
    assert "bulk download oracle_tags" in capsys.readouterr().out


def test_stopped_archive_download_can_start_again(tmp_path, monkeypatch):
    """Leftovers of a stopped clone are replaced, and git's lock files are removed."""
    root = tmp_path / "MTGODecklistCache"
    leftover = tmp_path / "MTGODecklistCache.part" / "old.txt"
    leftover.parent.mkdir()
    leftover.write_text("x")
    leftover.chmod(0o444)  # read-only, like git's own files
    real_run = subprocess.run

    def fake_run(args, **kw):
        if "clone" in args:
            assert not leftover.exists()
            return real_run(["git", "init", "-q", args[-1]], check=True)
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(decklistcache.subprocess, "run", fake_run)
    decklistcache.download(root, "modern")
    assert (root / ".git").is_dir() and not leftover.parent.exists()
    lock = root / ".git" / "index.lock"
    lock.write_text("")
    decklistcache.clear_locks(root)
    assert not lock.exists()
