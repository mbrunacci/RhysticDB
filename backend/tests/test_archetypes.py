import random

import pytest

from rhysticdb.analysis import archetypes as arch
from rhysticdb.analysis.model import ModelCache
from rhysticdb.meta.importer import import_tournament
from rhysticdb.meta.schema import init_meta

from .test_model import legacy_event

SMALL = arch.Params(min_card_decks=1, min_cluster_size=5, min_samples=3)


def burn(rng):
    return {"Lightning Bolt": 4, "Fire // Ice": rng.choice([1, 2, 3]),
            "Relentless Rats": rng.choice([2, 3, 4]), "Mountain": 20}  # fmt: skip


def tempo(rng):
    return {"Delver of Secrets": 4, "Counterspell": rng.choice([2, 3, 4]),
            "Æther Vial": rng.choice([1, 2, 4]), "Mountain": 18}  # fmt: skip


@pytest.fixture
def aconn(conn):
    """30 burn and 30 tempo lists (with varying copies) in legacy."""
    init_meta(conn)
    rng = random.Random(0)
    for i in range(6):
        import_tournament(conn, legacy_event(i, [burn(rng), tempo(rng)] * 5))
    return conn


def burn_archetype(result):
    return next(a for a in result.archetypes if "bolt" in a.centroid)


def test_deck_vector_and_cosine():
    idf = {"a": 2.0, "b": 1.0}
    vec = arch.deck_vector({"a": 4, "b": 4, "basic": 20}, idf, skip={"basic"})
    assert set(vec) == {"a", "b"} and vec["a"] == pytest.approx(2 * vec["b"])
    assert arch.cosine(vec, vec) == pytest.approx(1.0)
    # A card the model never saw weighs as much as the rarest known card
    odd = arch.deck_vector({"a": 1, "new": 1}, idf)
    assert odd["new"] == pytest.approx(odd["a"])
    assert arch.deck_vector({}, idf) == {}


def test_build_finds_both_archetypes(aconn):
    result = arch.build(aconn, "legacy", SMALL)
    assert len(result.archetypes) == 2 and result.decks == 60
    assert len(result.members) == 60  # every deck placed
    b = burn_archetype(result)
    assert b.decks == 30 and b.share == 0.5
    assert {s["oracle_id"] for s in b.signature} >= {"bolt", "rats"}
    assert "mountain" not in b.centroid  # basic lands say nothing about the archetype
    assert b.colors == "R" and b.label.startswith("Mono-Red Lightning Bolt")
    tempo = next(a for a in result.archetypes if a is not b)
    assert tempo.label.startswith("Mono-Blue ")  # its most typical spell, then the style
    from rhysticdb.analysis.playstyle import STYLES

    assert all(a.playstyle in STYLES and a.label.endswith(a.playstyle) for a in result.archetypes)
    assert result.style_scale["mv"][1] > 0


def test_save_load_and_match(aconn):
    result = arch.build(aconn, "legacy", SMALL)
    arch.save(aconn, result)
    arch.save(aconn, result)  # saving again replaces, never duplicates
    model = arch.ArchetypeModel.load(aconn, "legacy")
    assert len(model.archetypes) == 2
    assert len(arch.deck_archetypes(aconn, "legacy")) == 60

    (best, sim), (other, other_sim) = model.match({"bolt": 4, "rats": 4, "mountain": 20}, top=2)
    assert "bolt" in best.centroid and sim > 0.8 and sim >= best.min_similarity
    assert other_sim < 0.1
    # A deck of cards no tournament deck plays is like no archetype
    (_, odd_sim), *_ = model.match({"dwarves": 4, "mountain": 20})
    assert odd_sim == 0


def test_too_few_decks_and_clearing(aconn):
    arch.save(aconn, arch.build(aconn, "legacy", SMALL))
    empty = arch.build(aconn, "modern", SMALL)
    assert empty.archetypes == [] and empty.decks == 0
    huge = arch.Params(min_card_decks=1, min_cluster_size=100)
    none = arch.build(aconn, "legacy", huge)
    assert none.archetypes == []
    arch.save(aconn, none)  # an empty build clears the old archetypes
    assert arch.ArchetypeModel.load(aconn, "legacy") is None
    assert arch.deck_archetypes(aconn, "legacy") == {}


def test_reimport_drops_assignments(aconn):
    arch.save(aconn, arch.build(aconn, "legacy", SMALL))
    import_tournament(aconn, legacy_event(0, [burn(random.Random(1))]))  # replaces event t0
    assert len(arch.deck_archetypes(aconn, "legacy")) == 50


def test_analyse_lists_closest_archetypes(aconn):
    cache = ModelCache()
    assert cache.get(aconn, "legacy").analyse(aconn, {"bolt": 4})["archetypes"] == []
    arch.save(aconn, arch.build(aconn, "legacy", SMALL))
    model = cache.get(aconn, "legacy")  # rebuilt: the archetypes changed
    first, second = model.analyse(aconn, {"bolt": 4, "mountain": 20})["archetypes"][:2]
    assert first["label"].startswith("Mono-Red") and first["fits"] and not second["fits"]
    cards = {c["name"]: c["in_deck"] for c in first["cards"]}
    assert cards["Lightning Bolt"] is True and cards["Relentless Rats"] is False
