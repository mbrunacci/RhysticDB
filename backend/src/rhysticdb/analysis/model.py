"""Everything needed to analyse decks of one format, built once and kept in memory.

Building takes a few seconds for tens of thousands of decks (loading, co-occurrence,
profiles), after which a suggestion takes well under a second. ModelCache rebuilds a
format's model automatically when new tournament data has been imported.
"""

from __future__ import annotations

import math
import sqlite3
import threading
import time
from dataclasses import dataclass
from functools import partial

import numpy as np

from rhysticdb.analysis import mana, playstyle
from rhysticdb.analysis.archetypes import ArchetypeModel
from rhysticdb.analysis.benchmark import ProfileIndex, gap_report
from rhysticdb.analysis.cooccurrence import CoOccurrence
from rhysticdb.analysis.embeddings import CardSpace
from rhysticdb.analysis.features import CardFeatures, Deck, profile
from rhysticdb.analysis.winrates import WinRates, load_matches
from rhysticdb.decks.formats import legality
from rhysticdb.decks.stats import CURVE_BUCKETS
from rhysticdb.meta.importer import load_decks

# A deck's core cards: its most on-theme spells (cosine with the rest's theme at least
# CORE_MIN, and at least CORE_SHARE of the most on-theme card's).
CORE_MIN = 0.15
CORE_SHARE = 0.5


def _top_pct(scaled: float) -> float:
    """A scaled score (log(N / rank)) as "top x%" of the candidates."""
    return round(100 * math.exp(-scaled), 1)


def _core_share(deck: Deck, cards: list[str], core: set[str]) -> float:
    copies = sum(deck[c] for c in cards)
    return sum(deck[c] for c in cards if c in core) / copies if copies else 0.0


def legal_pool(conn: sqlite3.Connection, fmt: str) -> list[str]:
    """Every card legal (or restricted) in a format, from the local card database."""
    return [
        r[0]
        for r in conn.execute(
            "SELECT oracle_id FROM cards "
            "WHERE json_extract(legalities, ?) IN ('legal', 'restricted')",
            (f"$.{fmt}",),
        )
    ]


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
    winrates: WinRates | None = None
    land_model: mana.LandModel | None = None
    space: CardSpace | None = None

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
        winrates = WinRates.build(load_matches(conn, fmt)) if archetypes else None
        land_model = mana.LandModel.fit([decks[ids[0]] for ids, *_ in index.lists], feats)
        # Card embeddings for every legal card, played or not (for niche decks).
        feats.add(conn, legal_pool(conn, fmt))
        legal = ("legal", "restricted")
        pool = {c: info for c, info in feats.info.items()
                if legality(info, fmt) in legal and not feats.is_basic_land(c)}  # fmt: skip
        space = CardSpace.build(pool, feats.tags, feats.tag_labels) if pool else None
        return cls(fmt, decks, feats, cooc, index, time.monotonic() - start, key, archetypes,
                   winrates, land_model, space)  # fmt: skip

    def analyse(
        self, conn: sqlite3.Connection, deck: Deck, top: int = 20, theme: float = 0.5
    ) -> dict:
        """Synergy, suggested cards and the comparison with similar decks. `theme` (0 to 1)
        balances suggestions between competitive fit (0) and the deck's own theme (1)."""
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

        colors = self.colors(deck)

        def suggestable(oid: str) -> bool:  # legal, and within the deck's colours
            ident = set((self.feats.info.get(oid) or {}).get("color_identity") or ())
            return allowed(oid) and (not colors or ident <= colors)

        # Basic lands are in almost every deck, so they say little about which cards fit:
        # leave them out of the evidence (unless the deck is nothing but basics).
        evidence = [c for c in deck if not self.feats.is_basic_land(c)] or list(deck)
        # Co-occurrence alone, for the lands of the mana base.
        candidates = self.cooc.recommend(evidence, top=600, allow=allowed)
        # Competitive fit blended with the theme: the general suggestions are the top ones,
        # and the gap rows below pick the best of them that carry the tag they ask for.
        ranked = self.rank(deck, evidence, theme, suggestable)
        unknown = [c for c in deck if not self.cooc.count.get(c)]
        comparison = gap_report(deck, self.index, self.feats)
        theme_info, core, theme_tags = self.theme_report(deck)
        gaps, kept = self.gap_actions(deck, comparison, ranked, allowed, core=core,
                                      theme_tags=theme_tags, protect=theme > 0)  # fmt: skip
        if theme_info:
            theme_info["kept"] = kept
        fills = {}  # suggested card -> labels of the "increase" gaps it helps with
        for g in gaps:
            if g["direction"] == "increase":
                for c in g["cards"]:
                    fills.setdefault(c["oracle_id"], []).append(g["label"])
        return {
            "format": self.fmt,
            "decks": len(self.decks),
            "theme_weight": theme,
            "synergy": self.cooc.deck_synergy(deck),
            "unplayed": [{"oracle_id": c, "name": self.feats.name(c)} for c in unknown],
            "suggestions": [
                {
                    **s,
                    "share": round(s["decks"] / len(self.decks), 4) if self.decks else 0,
                    "fills": fills.get(s["oracle_id"], []),
                }
                for s in ranked[:top]
            ],  # fmt: skip
            "comparison": comparison,
            "gaps": gaps,
            "theme": theme_info,
            "archetypes": self.closest_archetypes(deck),
            "playstyle": self.playstyle(deck),
            "mana": self.mana_report(deck, comparison, candidates, allowed),
        }

    def colors(self, deck: Deck) -> set[str]:
        """The deck's colour identity (all its cards together)."""
        return {x for c in deck for x in (self.feats.info.get(c) or {}).get("color_identity") or ()}

    def rank(self, deck: Deck, evidence: list[str], weight: float, ok, n: int = 600) -> list:
        """Cards to add, best first: competitive fit and theme blended (embeddings.py).
        Each says how it ranks on both sides ("top 2%") and why: the deck cards tournament
        decks play it with, and the theme features it shares."""
        sp = self.space
        if sp is None:  # no card pool (no card database): co-occurrence only
            return [self._card(s.oracle_id, score=round(s.score, 3), fit=round(s.score, 3),
                               decks=s.decks, because=[self.feats.name(c) for c, _ in s.because],
                               competitive=None, on_theme=None, shares=[])
                    for s in self.cooc.recommend(evidence, top=n, allow=ok)]  # fmt: skip
        mask = np.array([c not in deck and ok(c) for c in sp.ids], dtype=bool)
        fit = sp.cooc_fit(self.cooc, evidence)
        centroid = sp.theme(deck, self.feats.is_land)
        score, f, t = sp.blend(fit, centroid, mask, weight)
        out = []
        for j in np.argsort(-score)[:n]:
            if not mask[j]:
                break
            c = sp.ids[j]
            out.append(self._card(
                c, score=round(float(score[j]), 3), fit=round(float(fit[j]), 3),
                decks=self.cooc.count.get(c, 0), because=self._because(c, evidence),
                competitive=_top_pct(f[j]), on_theme=_top_pct(t[j]),
                shares=sp.shared(c, centroid) if centroid is not None else [],
            ))  # fmt: skip
        return out

    def _because(self, oid: str, evidence: list[str], n: int = 3) -> list[str]:
        """The deck cards tournament decks play a card with most (positive NPMI)."""
        pairs = [(self.cooc.npmi(oid, d), d) for d in evidence if d != oid]
        pairs = sorted(((v, d) for v, d in pairs if v and v > 0), reverse=True)[:n]
        return [self.feats.name(d) for _, d in pairs]

    def theme_report(self, deck: Deck) -> tuple[dict | None, set[str], set[str]]:
        """The deck's theme in words, its core cards (the most on-theme spells) and the tags
        that weigh most in it. Core cards and theme tags are protected from "Reduce"."""
        sp = self.space
        centroid = sp.theme(deck, self.feats.is_land) if sp else None
        if centroid is None:
            return None, set(), set()
        scores = sp.theme_scores(deck, self.feats.is_land)
        best = max(scores.values(), default=0.0)
        core = {c for c, v in scores.items() if v >= max(CORE_MIN, CORE_SHARE * best)}
        cards = sorted((self._card(c, quantity=deck[c], on_theme=scores[c]) for c in core),
                       key=lambda c: (-c["on_theme"], c["name"]))  # fmt: skip
        info = {"features": sp.top_features(centroid, 8), "core": cards}
        return info, core, sp.theme_tags(centroid)

    def _matches(self, key: str, tag_ids: list[str], oid: str) -> bool:
        """Whether a card counts towards a comparison row (lands, mana value or tags)."""
        if key == "lands":
            return self.feats.is_land(oid)
        if key == "mv":
            return not self.feats.is_land(oid)
        if key.startswith("curve:"):
            if self.feats.is_land(oid):
                return False
            cmc = (self.feats.info.get(oid) or {}).get("cmc") or 0
            return min(int(cmc), len(CURVE_BUCKETS) - 1) == int(key[6:])
        return bool(self.feats.tags.get(oid, set()) & set(tag_ids))

    def _card(self, oid: str, **extra) -> dict:
        info = self.feats.info.get(oid) or {}
        return {"oracle_id": oid, "name": self.feats.name(oid), "cmc": info.get("cmc") or 0,
                "image_normal": info.get("image_normal"), "image_back": info.get("image_back"),
                **extra}  # fmt: skip

    def gap_actions(
        self,
        deck: Deck,
        comparison: dict,
        ranked: list[dict],
        allowed,
        top: int = 5,
        per_gap: int = 30,
        core: set[str] = frozenset(),
        theme_tags: set[str] = frozenset(),
        protect: bool = False,
    ) -> tuple[list[dict], list[dict]]:
        """The `top` comparison rows furthest outside the similar decks' range, each with the
        cards that act on it: for "reduce", the deck's own cards of that kind, least
        connected to the rest of the deck first (core cards last); for "increase", suggested
        cards of that kind (ranked), topped up from the most similar lists if needed.

        With `protect`, a "reduce" row that is the deck's theme (one of its theme tags, or
        mostly core cards) is not a suggestion: it is returned in the second list instead,
        as what makes the deck different on purpose."""
        out, kept = [], []
        others = [c for c in deck if not self.feats.is_basic_land(c)]
        for row in [r for r in comparison["rows"] if r["outside"] > 0]:
            if len(out) >= top:
                break
            key, tags = row["key"], row["tag_ids"]
            direction = "reduce" if row["you"] > row["high"] else "increase"
            if direction == "reduce":
                mine = [c for c in deck if self._matches(key, tags, c)]
                if protect and self._is_theme(deck, row, mine, core, theme_tags):
                    own = [self._card(c, quantity=deck[c]) for c in mine]
                    kept.append({**row, "direction": direction, "cards": own})
                    continue
                cards = [self._card(c, quantity=deck[c], fit=self._fit(c, others),
                                    core=c in core) for c in mine]  # fmt: skip
                if key == "mv":  # cutting expensive spells lowers the average most
                    cards.sort(key=lambda c: (c["core"], -c["cmc"], c["name"]))
                else:  # core cards last; None (no data) after the known ones; weakest first
                    cards.sort(key=lambda c: (c["core"], c["fit"] is None, c["fit"] or 0,
                                              c["name"]))  # fmt: skip
            else:
                ok = partial(self._raises, key, tags, row["you"])
                cards = [c for c in ranked if ok(c["oracle_id"])][:per_gap]
                if len(cards) < top:
                    cards += self._from_neighbours(comparison, deck, ok, allowed, cards)
            out.append({**row, "direction": direction, "cards": cards[:per_gap]})
        return out, kept

    def _is_theme(self, deck, row, mine, core, theme_tags) -> bool:
        """Whether a tag row is the deck's theme: one of its tags weighs much in the theme,
        or its cards are clearly more often core cards than the deck's spells in general
        (at least half, and 15 points above the deck's share; a tribal deck whose spells
        are nearly all core keeps getting advice on the rest)."""
        if not row["tag_ids"] or not mine:
            return False
        if set(row["tag_ids"]) & theme_tags:
            return True
        spells = [c for c in deck if not self.feats.is_land(c)]
        overall = _core_share(deck, spells, core)
        return _core_share(deck, mine, core) >= max(0.5, overall + 0.15)

    def _raises(self, key: str, tags: list[str], you: float, oid: str) -> bool:
        """Whether adding the card moves the deck up on a row (for mana value: above average)."""
        if key == "mv":
            cmc = (self.feats.info.get(oid) or {}).get("cmc") or 0
            return not self.feats.is_land(oid) and cmc > you
        return self._matches(key, tags, oid)

    def _fit(self, oid: str, others: list[str]) -> float | None:
        """Average NPMI of a deck card with the deck's other cards (None: never seen)."""
        if not self.cooc.count.get(oid):
            return None
        vals = [self.cooc.npmi(oid, c) or 0.0 for c in others if c != oid]
        return round(sum(vals) / len(vals), 3) if vals else None

    def _from_neighbours(self, comparison, deck, ok, allowed, have) -> list[dict]:
        """Cards of the right kind that the most similar tournament lists play."""
        seen = {c["oracle_id"] for c in have} | set(deck)
        counts: dict[str, int] = {}
        for n in comparison["neighbours"]:
            for c in self.decks.get(n["deck_ids"][0], {}):
                if c not in seen and ok(c) and allowed(c):
                    counts[c] = counts.get(c, 0) + 1
        ranked = sorted(counts, key=lambda c: (-counts[c], self.feats.name(c)))
        return [self._card(c, fit=None, similar_lists=counts[c], because=[]) for c in ranked]

    # Mana base ---------------------------------------------------------------------------

    def mana_report(self, deck: Deck, comparison: dict, candidates: list, allowed) -> dict:
        """Land count (fitted formula and similar decks) and coloured sources per colour
        (Karsten's method, see analysis/mana.py), each with cards to add or cut."""
        size = sum(deck.values())
        lands = sum(q for c, q in deck.items() if self.feats.is_land(c))
        needs, sources = mana.color_needs(deck, self.feats)
        colors = [n.color for n in needs]
        basics = {c for c in deck if self.feats.is_basic_land(c)}
        basic_colors = {col for c in basics for col in self._makes(c, set())}
        others = [c for c in deck if not self.feats.is_basic_land(c)]

        p = profile(deck, self.feats)
        helpers = mana.cheap_helpers(deck, self.feats)
        recommended = None
        if self.land_model and size:
            per60 = self.land_model.predict(p.average_mv, helpers * 60 / size)
            recommended = round(per60 * size / 60)
        similar = comparison.get("lands")
        typical = round(similar["typical"] * size / 60) if similar and size else None
        land_dir = None
        if recommended is not None and abs(lands - recommended) >= 2:
            land_dir = "reduce" if lands > recommended else "increase"
        if land_dir == "reduce":
            land_cards = self._own(deck, [c for c in deck if self.feats.is_land(c)], others)
        elif land_dir == "increase":
            short = min(needs, key=lambda n: n.sources / (n.needed or 99), default=None)
            land_cards = self._land_picks(deck, candidates, allowed, colors, basic_colors,
                                          short.color if short else None)  # fmt: skip
        else:
            land_cards = []

        out_colors = []
        for n in needs:
            short = n.needed is None or n.sources < n.needed
            item = {
                "color": n.color, "name": mana.COLOR_WORDS[n.color], "sources": n.sources,
                "needed": n.needed, "pips": n.pips, "turn": n.turn, "chance": n.chance,
                "card": self._card(n.card), "cost": (self.feats.info.get(n.card) or {}).get(
                    "mana_cost", ""), "short": short, "add": [], "cut": [],
            }  # fmt: skip
            if short:
                item["add"] = self._land_picks(deck, candidates, allowed, colors, basic_colors,
                                               n.color)  # fmt: skip
                cut = [c for c in deck if self.feats.is_land(c)
                       and n.color not in self._makes(c, basic_colors)]  # fmt: skip
                item["cut"] = self._own(deck, cut, others, basics_first=True)
            out_colors.append(item)
        return {
            "size": size,
            "lands": {
                "you": lands, "recommended": recommended, "typical": typical,
                "direction": land_dir, "cards": land_cards,
                "average_mv": round(p.average_mv, 2), "helpers": helpers,
                "formula": self.land_model.as_dict() if self.land_model else None,
            },
            "colors": out_colors,
            "sources": {c: v for c, v in sources.items() if v or c in colors},
        }  # fmt: skip

    def _makes(self, oid: str, basic_colors: set[str]) -> set[str]:
        return mana.land_colors(self.feats.info.get(oid) or {}, basic_colors)

    def _own(self, deck: Deck, oids: list[str], others: list[str], basics_first=False) -> list:
        """The deck's own cards for cutting, least connected to the rest first."""
        cards = [self._card(c, quantity=deck[c], fit=self._fit(c, others)) for c in oids]
        if basics_first:  # a basic is the easiest land to swap
            basic = {c for c in oids if self.feats.is_basic_land(c)}
            cards.sort(key=lambda c: (c["oracle_id"] not in basic, c["fit"] or 0, c["name"]))
        else:
            cards.sort(key=lambda c: (c["fit"] is None, c["fit"] or 0, c["name"]))
        return cards

    def _land_picks(self, deck, candidates, allowed, colors, basic_colors, need, top=30):
        """Lands to add: they make `need` (if given) and only the deck's colours. Lands
        tournament decks play with yours come first (by fit), then other popular lands of
        the format, then the basic land of that colour."""
        deck_colors = set(colors)
        ranked = [s.oracle_id for s in candidates]
        ranked += [c for c, _ in self.cooc.count.most_common() if c not in set(ranked)]
        out = []
        for c in ranked:
            if c in deck or not self.feats.is_land(c) or not allowed(c):
                continue
            makes = self._makes(c, basic_colors | deck_colors) - {"C"}
            if not makes or (need and need not in makes) or not makes <= deck_colors:
                continue
            fit = next((round(s.score, 3) for s in candidates if s.oracle_id == c), None)
            out.append(self._card(c, fit=fit, decks=self.cooc.count.get(c, 0),
                                  makes="".join(x for x in mana.WUBRG if x in makes)))  # fmt: skip
            if len(out) >= top - 1:
                break
        basic = self._basic(need) if need else None
        if basic:
            out.append(self._card(basic, fit=None, decks=None, makes=need))
        return out

    def _basic(self, color: str) -> str | None:
        name = {v: k for k, v in mana.BASIC_TYPES.items()}[color]
        found = (
            c for c, info in self.feats.info.items()
            if info.get("name") == name and self.feats.is_basic_land(c)
        )  # fmt: skip
        return next(found, None)

    def closest_archetypes(self, deck: Deck, top: int = 3) -> list[dict]:
        """The archetypes most like the deck, and which of their typical cards it plays."""
        if not self.archetypes:
            return []
        out = []
        for i, (a, sim) in enumerate(self.archetypes.match(deck, top=top)):
            out.append(
                {
                    "id": a.id,
                    "label": a.label,
                    "playstyle": a.playstyle,
                    "colors": a.colors,
                    "similarity": sim,
                    "fits": sim >= a.min_similarity,
                    "decks": a.decks,
                    "share": a.share,
                    "cards": [
                        self._card(s["oracle_id"], share=s["share"], in_deck=s["oracle_id"] in deck)
                        for s in a.signature
                    ],  # fmt: skip
                    "win_rate": self.winrates.archetype(a.id) if self.winrates else None,
                    "matchups": self.matchups(a.id) if i == 0 else None,
                }
            )
        return out

    def playstyle(self, deck: Deck) -> dict | None:
        """The deck's own playstyle, judged against the format's archetypes."""
        if not self.archetypes or not self.archetypes.style_scale:
            return None
        style, scores = playstyle.classify(playstyle.features(deck, self.feats),
                                           self.archetypes.style_scale)  # fmt: skip
        return {"style": style, "scores": scores}

    def label(self, archetype_id: int) -> str:
        by_id = {a.id: a.label for a in self.archetypes.archetypes} if self.archetypes else {}
        return by_id.get(archetype_id, str(archetype_id))

    def matchups(
        self, archetype_id: int, min_field: float = 0.01, min_games: int = 30, top: int = 3
    ) -> dict | None:
        """Best and worst matchups against archetypes with at least `min_field` of the field,
        from at least `min_games` games."""
        if not self.winrates or archetype_id not in self.winrates.strength:
            return None
        rows = []
        for b, share in self.winrates.field.items():
            m = self.winrates.matchup(archetype_id, b)
            if m and share >= min_field and m["games"] >= min_games:
                rows.append({"id": b, "label": self.label(b), "field_share": round(share, 4), **m})
        rows.sort(key=lambda r: -r["win_rate"])
        return {"best": rows[:top], "worst": rows[::-1][:top]}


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

    def clear(self) -> None:
        """Forget every model, e.g. after new card data (which `data_key` doesn't see)."""
        with self._lock:
            self._models.clear()


CACHE = ModelCache()
