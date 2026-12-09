import pytest

from rhysticdb.analysis import mana
from rhysticdb.analysis.features import CardFeatures


def test_pips():
    assert mana.pips("{1}{G}{G}") == {"G": 2}
    assert mana.pips("{W}{U}") == {"W": 1, "U": 1}
    assert mana.pips("{W/U}{G/P}{2}") == {}  # hybrid and Phyrexian can be paid otherwise
    assert mana.pips("{R} // {2}{U}") == {"R": 1}  # front face only


@pytest.mark.parametrize(
    ("pips", "turn", "karsten"),
    [(1, 1, 14), (1, 2, 13), (2, 2, 20), (1, 3, 12), (2, 3, 18), (3, 3, 23)],
)
def test_sources_close_to_karsten(pips, turn, karsten):
    # Karsten's 60-card table (24 lands) also models mulligans: allow one land either way
    assert abs(mana.sources_needed(pips, turn, 24, 60) - karsten) <= 1


def test_chance_grows_with_sources_and_impossible_cases():
    low, high = mana.chance(8, 1, 1, 24, 60), mana.chance(16, 1, 1, 24, 60)
    assert 0 < low < high < 1
    assert mana.chance(24, 1, 1, 24, 60) == 1.0  # every land makes the colour
    assert mana.sources_needed(3, 3, 2, 60) is None  # three pips, two lands


def test_land_colors_and_fetches():
    assert mana.land_colors({"produced_mana": ["G", "W"]}, set()) == {"G", "W"}
    heath = {"oracle_text": "Search your library for a Forest or Plains card, put it onto..."}
    assert mana.land_colors(heath, set()) == {"G", "W"}
    wilds = {"oracle_text": "Search your library for a basic land card, put it onto..."}
    assert mana.land_colors(wilds, {"R", "U"}) == {"R", "U"}
    assert mana.land_colors({"oracle_text": "Draw a card."}, {"R"}) == set()


def test_color_needs(conn):
    feats = CardFeatures(conn, ["bolt", "mountain", "cspell"])
    feats.info["mountain"]["produced_mana"] = ["R"]  # the fake card has none
    needs, sources = mana.color_needs({"bolt": 4, "cspell": 4, "mountain": 22}, feats)
    by = {n.color: n for n in needs}
    assert sources["R"] == 22 and sources["U"] == 0
    assert by["R"].needed and by["R"].sources >= by["R"].needed
    assert by["U"].pips == 2 and by["U"].turn == 2 and by["U"].chance == 0.0
    assert by["U"].card == "cspell"


def test_land_model_recovers_a_known_line(conn):
    feats = CardFeatures(conn, ["bolt", "fireice", "mountain"])  # mana value 1 and 4
    decks = []
    for i in range(30):  # 60-card decks, average mana value from 1.3 to 3.7
        share = 0.1 + 0.8 * i / 29  # share of the spells that cost 4
        lands = round(16 + 2 * (1 + 3 * share))
        pricey = round(share * (60 - lands))
        decks.append({"bolt": 60 - lands - pricey, "fireice": pricey, "mountain": lands})
    model = mana.LandModel.fit(decks, feats)
    assert model.lists == len(decks)
    assert model.per_mv == pytest.approx(2, abs=0.3)
    assert model.predict(2.0, 0) == pytest.approx(20, abs=0.6)
