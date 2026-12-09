import pytest

from rhysticdb.config import settings


@pytest.fixture(autouse=True)
def isolated_data(tmp_path, monkeypatch):
    """Never touch the real data/ folder from tests."""
    monkeypatch.setattr(settings, "data_dir", tmp_path / "data")
    monkeypatch.setattr(settings, "db_path", tmp_path / "data" / "test.sqlite")


@pytest.fixture
def conn(tmp_path):
    """A fresh database with the fake cards imported."""
    from rhysticdb import db
    from rhysticdb.cards.repo import import_cards
    from rhysticdb.cards.tags import import_tags

    from .fake_cards import ALL, TAGS

    c = db.connect(tmp_path / "cards.sqlite")
    db.init_db(c)
    import_cards(c, ALL, "2026-12-08T10:02:03+00:00")
    import_tags(c, TAGS, "2026-12-08T10:00:32+00:00")
    yield c
    c.close()
