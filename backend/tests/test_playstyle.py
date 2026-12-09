import sqlite3

from rhysticdb.analysis import archetypes as arch
from rhysticdb.analysis import playstyle as ps
from rhysticdb.meta.schema import init_meta


def f(**kw):
    base = dict.fromkeys(ps.FEATURES, 0.0) | {"mv": 2.5, "creatures": 15, "cheap": 20}
    return base | kw


# Five made-up archetypes: an average one and one clearly of each style
GROUPS = [
    f(interaction=8, draw=8, ramp=2, combo=2),
    f(mv=1.5, creatures=28, cheap=34, interaction=6, draw=2, burn=8, combo=1),
    f(mv=3.0, creatures=6, cheap=14, interaction=20, draw=16, ramp=1, combo=1),
    f(mv=4.2, creatures=12, cheap=10, interaction=6, draw=6, ramp=24, combo=0),
    f(mv=2.0, creatures=8, cheap=26, interaction=4, draw=10, ramp=2, combo=22),
]


def test_classify_each_style():
    sc = ps.scale(GROUPS)
    styles = [ps.classify(g, sc)[0] for g in GROUPS]
    assert styles == ["Midrange", "Aggro", "Control", "Ramp", "Combo"]
    style, scores = ps.classify(GROUPS[1], sc)
    assert set(scores) == {"Aggro", "Control", "Ramp", "Combo"} and scores["Aggro"] > 1.5


def test_features_per_60(conn):
    from rhysticdb.analysis.features import CardFeatures

    feats = CardFeatures(conn, ["delver", "mountain"])
    out = ps.features({"delver": 4, "mountain": 26}, feats)  # 30 cards: doubled to 60
    assert out["creatures"] == 8 and out["cheap"] == 8 and out["mv"] == 1


def test_archetype_names_disambiguate(conn):
    from rhysticdb.analysis.features import CardFeatures

    feats = CardFeatures(conn, ["bolt", "fireice", "delver"])
    sig = lambda *ids: [{"oracle_id": i, "share": 1, "overall": 0.5} for i in ids]  # noqa: E731
    a = arch.Archetype("", "R", 10, 0.5, 0.5, sig("bolt", "fireice"), {}, playstyle="Aggro")
    b = arch.Archetype("", "R", 10, 0.5, 0.5, sig("bolt", "delver"), {}, playstyle="Aggro")
    c = arch.Archetype("", "U", 10, 0.5, 0.5, sig("delver"), {}, playstyle="Control")
    arch.name_archetypes([a, b, c], feats)
    assert c.label == "Mono-Blue Delver of Secrets Control"
    assert a.label == "Mono-Red Lightning Bolt, Fire Aggro"  # same first card: add the second
    assert b.label == "Mono-Red Lightning Bolt, Delver of Secrets Aggro"


def test_old_database_gets_new_columns(tmp_path):
    conn = sqlite3.connect(tmp_path / "old.sqlite")
    conn.executescript(
        "CREATE TABLE meta_archetype_models (format TEXT PRIMARY KEY, built_at TEXT, decks INT,"
        " params TEXT, idf TEXT);"
        "CREATE TABLE meta_archetypes (id INTEGER PRIMARY KEY, format TEXT, label TEXT);"
    )
    init_meta(conn)
    init_meta(conn)  # running it again is harmless
    cols = {r[1] for r in conn.execute("PRAGMA table_info(meta_archetypes)")}
    assert "playstyle" in cols
    cols = {r[1] for r in conn.execute("PRAGMA table_info(meta_archetype_models)")}
    assert "style_scale" in cols
