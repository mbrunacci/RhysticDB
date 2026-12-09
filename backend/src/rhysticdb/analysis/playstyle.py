"""Playstyle of a deck or archetype: Aggro, Midrange, Control, Ramp or Combo.

No source labels decks this way, so this is a rule of thumb built from the deck's numbers,
each compared with the format's archetypes (as a z-score: how many standard deviations above
or below the typical archetype):

  * Aggro: many creatures and cheap spells, low mana value, burn helps, little card draw.
  * Control: lots of interaction (removal, counterspells, discard) and card draw, few creatures.
  * Ramp: lots of mana acceleration, plus either an above-average mana value or a very high
    ramp count (mana dorks count half: a creature deck's elves don't make it Ramp).
  * Combo: many combo enablers (rituals, cost reducers, reanimation, cascade, storm, free
    spells, alternate win conditions).
  * Midrange: none of the above stands out.

Known weakness: combo decks whose engine isn't one of those enablers (Goblin Charbelcher,
Neoform, Crashing Footfalls) look like Control or Midrange. Spotting them properly needs
combo data (for example Commander Spellbook), which we don't have yet.
"""

from __future__ import annotations

import statistics
from collections.abc import Iterable

from rhysticdb.analysis.features import CardFeatures, Deck, profile
from rhysticdb.decks.stats import front_type

STYLES = ("Aggro", "Midrange", "Control", "Ramp", "Combo")

# Scryfall Tagger tags by stable id (never by label); the label is only a reminder.
INTERACTION = (
    "444f824c-f910-4530-9dbe-ede7a84cd7f9",  # removal
    "690fc968-48ba-4854-a948-3db6bf19d3a9",  # counterspell
    "fce2f2c1-bb65-45e8-8c0a-dd66093067d7",  # discard
)
CARD_ADVANTAGE = "a9b682a7-47ed-4d0d-8a2f-30e9d075525f"  # card advantage
RAMP = "2f3e4ad7-5e60-41b4-bdbc-653f16869cf6"  # ramp (mana dorks included, via the hierarchy)
MANA_DORK = "bb6c0ff7-302d-48ff-aee9-5cfefd44e351"  # mana dork: counts half, see features()
BURN = "0641a74c-4dd5-426d-be58-2ab86d71995d"  # burn (also counted as removal)
COMBO = (
    "e6ca4e8a-7261-4e96-afb0-9b07777b2481",  # ritual
    "1a8e9788-b694-4330-a1a4-1aed6183bd57",  # cost reducer
    "524d7da0-9b4b-4567-bf38-a867673e21f3",  # reanimate
    "a9e54ad1-076b-4a02-ad34-4e520ef95248",  # gives cascade
    "4197aed6-97bc-4a55-be39-09c29ce79b26",  # gains cascade
    "09606a67-4fc0-494f-a46d-f09cb7c0ce56",  # storm-like
    "0c0b2a6b-a5d3-4f73-ab9c-83af951a7a74",  # gives storm
    "67db1fb0-26bd-49a0-9766-84ed4069dbdd",  # alternate win condition
    "4c406bdb-5e52-4a8d-bf0c-774138bda127",  # free-cast-another
)
FEATURES = ("mv", "creatures", "cheap", "interaction", "draw", "ramp", "burn", "combo")
THRESHOLD = 1.5  # a style score needed to beat Midrange
COMBO_Z = 1.0  # combo enablers this far above typical make a deck Combo
RAMP_MV_Z = 0.3  # Ramp also needs a mana value this far above typical...
RAMP_Z = 1.5  # ...or this much ramp (Amulet Titan: cheap spells, lots of ramp)


def features(deck: Deck, feats: CardFeatures) -> dict[str, float]:
    """The deck's numbers, per 60 cards (average mana value as is)."""
    p = profile(deck, feats)
    per = 60 / p.total if p.total else 0.0

    def tags(ids: Iterable[str]) -> float:
        return sum(p.tag_counts.get(t, 0) for t in ids) * per

    creatures = sum(q for c, q in deck.items() if "Creature" in front_type(feats.info.get(c) or {}))
    burn = tags([BURN])
    return {
        "mv": p.average_mv,
        "creatures": creatures * per,
        "cheap": sum(p.curve[:3]) * per,  # spells of mana value 0 to 2
        "interaction": tags(INTERACTION) - 0.5 * burn,  # burn is often aimed at the face
        "draw": tags([CARD_ADVANTAGE]),
        # a creature deck's elves are ramp too, but they don't make it a Ramp deck
        "ramp": tags([RAMP]) - 0.5 * tags([MANA_DORK]),
        "burn": burn,
        "combo": tags(COMBO),
    }


def mean_features(decks: Iterable[Deck], feats: CardFeatures) -> dict[str, float]:
    rows = [features(d, feats) for d in decks]
    return {k: statistics.fmean(r[k] for r in rows) for k in FEATURES} if rows else {}


def scale(groups: list[dict[str, float]]) -> dict[str, list[float]]:
    """Mean and standard deviation of each feature over the format's archetypes (each counts
    once, however many decks it has), for turning a deck's numbers into z-scores."""
    out = {}
    for k in FEATURES:
        vals = [g[k] for g in groups]
        out[k] = [statistics.fmean(vals), statistics.pstdev(vals) or 1.0] if vals else [0.0, 1.0]
    return out


def classify(f: dict[str, float], sc: dict[str, list[float]]) -> tuple[str, dict[str, float]]:
    """The playstyle and the scores behind it."""
    z = {k: (f[k] - sc[k][0]) / sc[k][1] for k in FEATURES}
    scores = {
        "Aggro": z["creatures"] + z["cheap"] - z["mv"] + 0.5 * z["burn"] - 0.5 * z["draw"],
        "Control": z["interaction"] + z["draw"] - z["creatures"] + 0.5 * z["mv"],
        "Ramp": 1.5 * z["ramp"] + z["mv"] - 0.5 * z["cheap"],
        "Combo": 2 * z["combo"] - 0.5 * z["interaction"],
    }
    scores = {k: round(v, 2) for k, v in scores.items()}
    ramp = scores["Ramp"] >= THRESHOLD and scores["Ramp"] == max(scores.values())
    if ramp and (z["mv"] >= RAMP_MV_Z or z["ramp"] >= RAMP_Z):
        return "Ramp", scores
    if z["combo"] >= COMBO_Z:
        return "Combo", scores
    best = max(("Aggro", "Control"), key=scores.get)
    return (best if scores[best] >= THRESHOLD else "Midrange"), scores
