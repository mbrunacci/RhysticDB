"""Everything needed to analyse decks of one format, built once and kept in memory.

Building takes a few seconds for tens of thousands of decks (loading, co-occurrence,
profiles), after which a suggestion takes well under a second. ModelCache rebuilds a
format's model automatically when new tournament data has been imported.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from dataclasses import dataclass

from rhysticdb.analysis.archetypes import ArchetypeModel
from rhysticdb.analysis.benchmark import ProfileIndex, gap_report
from rhysticdb.analysis.cooccurrence import CoOccurrence
from rhysticdb.analysis.features import CardFeatures, Deck
from rhysticdb.decks.formats import legality
from rhysticdb.meta.importer import load_decks


@dataclass
class FormatModel:
    fmt: str
    decks: dict[int, Deck]
    feats: CardFeatures
    cooc: CoOccurrence
    index: ProfileIndex
    built_in: float
    data_key: tuple
    archetypes: ArchetypeModel | None = None

    @classmethod
    def build(cls, conn: sqlite3.Connection, fmt: str) -> FormatModel:
        start = time.monotonic()
        key = data_key(conn, fmt)
        decks = load_decks(conn, fmt)
        feats = CardFeatures(conn, {c for d in decks.values() for c in d})
        cooc = CoOccurrence(d.keys() for d in decks.values())
        index = ProfileIndex(decks, feats)
        archetypes = ArchetypeModel.load(conn, fmt)
        if archetypes:  # names of the cards that describe each archetype
            feats.add(conn, {s["oracle_id"] for a in archetypes.archetypes for s in a.signature})
        return cls(fmt, decks, feats, cooc, index, time.monotonic() - start, key, archetypes)

    def analyse(self, conn: sqlite3.Connection, deck: Deck, top: int = 20) -> dict:
        """Synergy, suggested cards and the comparison with similar decks."""
        missing = [c for c in deck if c not in self.feats.info]
        if missing:  # the user's deck may hold cards no tournament deck plays
            self.feats.add(conn, missing)

        def allowed(oid: str) -> bool:
            card = self.feats.info.get(oid)
            return (
                bool(card)
                and legality(card, self.fmt) in ("legal", "restricted")
                and not self.feats.is_basic_land(oid)
            )

        # Basic lands are in almost every deck, so they say little about which cards fit:
        # leave them out of the evidence (unless the deck is nothing but basics).
        evidence = [c for c in deck if not self.feats.is_basic_land(c)] or list(deck)
        suggestions = self.cooc.recommend(evidence, top=top, allow=allowed)
        unknown = [c for c in deck if not self.cooc.count.get(c)]
        return {
            "format": self.fmt,
            "decks": len(self.decks),
            "synergy": self.cooc.deck_synergy(deck),
            "unplayed": [{"oracle_id": c, "name": self.feats.name(c)} for c in unknown],
            "suggestions": [
                {
                    "oracle_id": s.oracle_id,
                    "name": self.feats.name(s.oracle_id),
                    "image_normal": (self.feats.info.get(s.oracle_id) or {}).get("image_normal"),
                    "score": round(s.score, 3),
                    "decks": s.decks,
                    "share": round(s.decks / len(self.decks), 4) if self.decks else 0,
                    "because": [
                        {"name": self.feats.name(c), "npmi": round(v, 2)} for c, v in s.because
                    ],  # fmt: skip
                }
                for s in suggestions
            ],
            "comparison": gap_report(deck, self.index, self.feats),
            "archetypes": self.closest_archetypes(deck),
        }

    def closest_archetypes(self, deck: Deck, top: int = 3) -> list[dict]:
        """The archetypes most like the deck, and which of their typical cards it plays."""
        if not self.archetypes:
            return []
        out = []
        for a, sim in self.archetypes.match(deck, top=top):
            out.append(
                {
                    "id": a.id,
                    "label": a.label,
                    "colors": a.colors,
                    "similarity": sim,
                    "fits": sim >= a.min_similarity,
                    "decks": a.decks,
                    "share": a.share,
                    "cards": [
                        {
                            "oracle_id": s["oracle_id"],
                            "name": self.feats.name(s["oracle_id"]),
                            "share": s["share"],
                            "in_deck": s["oracle_id"] in deck,
                        }
                        for s in a.signature
                    ],  # fmt: skip
                }
            )
        return out


def data_key(conn: sqlite3.Connection, fmt: str) -> tuple:
    """Changes whenever this format's tournament data or tag visibility changes."""
    events = conn.execute(
        "SELECT COUNT(*), MAX(id), MAX(imported_at) FROM meta_events WHERE format = ?", (fmt,)
    ).fetchone()
    hidden = conn.execute("SELECT COUNT(*), SUM(length(id)) FROM tags WHERE hidden = 1").fetchone()
    archetypes = conn.execute(
        "SELECT built_at FROM meta_archetype_models WHERE format = ?", (fmt,)
    ).fetchone()
    return tuple(events) + tuple(hidden) + (archetypes[0] if archetypes else None,)


class ModelCache:
    """One model per format, rebuilt when the data changes. Thread-safe."""

    def __init__(self):
        self._models: dict[str, FormatModel] = {}
        self._lock = threading.Lock()

    def get(self, conn: sqlite3.Connection, fmt: str) -> FormatModel:
        with self._lock:
            model = self._models.get(fmt)
            if model is None or model.data_key != data_key(conn, fmt):
                model = FormatModel.build(conn, fmt)
                self._models[fmt] = model
            return model


CACHE = ModelCache()
