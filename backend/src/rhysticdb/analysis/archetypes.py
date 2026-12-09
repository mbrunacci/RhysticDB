"""Archetypes: groups of tournament decks that play mostly the same cards.

No source labels archetypes, so we find them by clustering, in four steps:

1. Every deck becomes a vector over cards: log(1 + copies) times the card's IDF (rare cards
   say more about a deck than staples like fetch lands), scaled to length 1. Basic lands are
   left out, and so are cards in fewer than `min_card_decks` decks.
2. HDBSCAN finds dense groups in a 64-dimension summary (truncated SVD) of those vectors.
   It finds fine *variants* (several Arclight Phoenix builds, say) and leaves decks that fit
   nowhere unlabelled.
3. Variants whose average decks are close (cosine distance below `merge_distance`) are
   merged into one archetype.
4. Unlabelled decks join the archetype they are most similar to, if their cosine similarity
   is at least `join_similarity`, or at least that of the archetype's least typical members
   (5th percentile) when that is lower. The rest (true oddballs) stay "other".

Each archetype is named after its colours, its most typical spell and its playstyle
(analysis/playstyle.py), e.g. "Selesnya Aven Interrupter Midrange". Building needs numpy
and scikit-learn and takes seconds to a couple of minutes; it runs from the CLI
(`python -m rhysticdb.meta archetypes`). Placing a deck in an archetype afterwards
(`ArchetypeModel.match`) is plain Python, fast enough for the web app.
"""

from __future__ import annotations

import json
import math
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timezone

from rhysticdb.analysis import playstyle
from rhysticdb.analysis.features import CardFeatures, Deck
from rhysticdb.meta.importer import load_decks

COLOR_NAMES = {
    "": "Colourless", "W": "Mono-White", "U": "Mono-Blue", "B": "Mono-Black",
    "R": "Mono-Red", "G": "Mono-Green", "WU": "Azorius", "UB": "Dimir", "BR": "Rakdos",
    "RG": "Gruul", "WG": "Selesnya", "WB": "Orzhov", "UR": "Izzet", "BG": "Golgari",
    "WR": "Boros", "UG": "Simic", "WUB": "Esper", "UBR": "Grixis", "BRG": "Jund",
    "WRG": "Naya", "WUG": "Bant", "WBG": "Abzan", "WUR": "Jeskai", "UBG": "Sultai",
    "WBR": "Mardu", "URG": "Temur", "UBRG": "Four-colour (no white)",
    "WBRG": "Four-colour (no blue)", "WURG": "Four-colour (no black)",
    "WUBG": "Four-colour (no red)", "WUBR": "Four-colour (no green)", "WUBRG": "Five-colour",
}  # fmt: skip
WUBRG = "WUBRG"
COLOR_SHARE = 0.12  # a colour counts if this share of the coloured spell copies has it
SIGNATURE_SIZE = 12
CENTROID_SIZE = 150  # card weights kept per archetype to place new decks


@dataclass
class Params:
    min_card_decks: int = 5
    svd_dims: int = 64
    min_cluster_size: int | None = None  # default: 0.25% of the decks, at least 10
    min_samples: int = 10
    merge_distance: float = 0.5
    join_similarity: float = 0.5  # see step 4 in the module docs
    join_percentile: float = 5

    def cluster_size(self, n: int) -> int:
        return self.min_cluster_size or max(10, round(n * 0.0025))


@dataclass
class Archetype:
    label: str
    colors: str
    decks: int
    share: float
    min_similarity: float
    signature: list[dict]  # [{"oracle_id", "share", "overall"}], most typical first
    centroid: dict[str, float]
    id: int | None = None
    playstyle: str = ""


@dataclass
class BuildResult:
    fmt: str
    params: Params
    idf: dict[str, float]
    archetypes: list[Archetype]
    members: dict[int, tuple[int, float]] = field(default_factory=dict)  # deck -> (index, sim)
    variants: int = 0
    decks: int = 0
    style_scale: dict[str, list[float]] = field(default_factory=dict)


# Vectors (shared by building and matching) -------------------------------------------------


def deck_vector(deck: Deck, idf: dict[str, float], skip=frozenset()) -> dict[str, float]:
    """The deck's unit-length TF-IDF vector. Cards the model has never seen get the highest
    IDF: an unusual card makes a deck less like every archetype."""
    unseen = max(idf.values(), default=1.0)
    vec = {c: math.log1p(q) * idf.get(c, unseen) for c, q in deck.items() if c not in skip and q}
    norm = math.sqrt(sum(v * v for v in vec.values()))
    return {c: v / norm for c, v in vec.items()} if norm else {}


def cosine(vec: dict[str, float], centroid: dict[str, float]) -> float:
    if len(vec) > len(centroid):
        vec, centroid = centroid, vec
    return sum(v * centroid.get(c, 0.0) for c, v in vec.items())


# Building ----------------------------------------------------------------------------------


def build(conn: sqlite3.Connection, fmt: str, params: Params | None = None) -> BuildResult:
    import numpy as np
    from scipy import sparse
    from sklearn.cluster import HDBSCAN, AgglomerativeClustering
    from sklearn.decomposition import TruncatedSVD
    from sklearn.preprocessing import normalize

    params = params or Params()
    decks = load_decks(conn, fmt)
    ids = sorted(decks)
    feats = CardFeatures(conn, {c for d in decks.values() for c in d})
    result = BuildResult(fmt, params, {}, [], decks=len(ids))
    if len(ids) < 2 * params.cluster_size(len(ids)):
        return result

    # 1. TF-IDF vectors
    df: dict[str, int] = {}
    for d in decks.values():
        for c in d:
            if not feats.is_basic_land(c):
                df[c] = df.get(c, 0) + 1
    cards = sorted(c for c, n in df.items() if n >= params.min_card_decks)
    col = {c: j for j, c in enumerate(cards)}
    n = len(ids)
    idf = np.array([math.log(n / df[c]) for c in cards])
    rows, cols, vals = [], [], []
    for r, i in enumerate(ids):
        for c, q in decks[i].items():
            if c in col:
                rows.append(r)
                cols.append(col[c])
                vals.append(math.log1p(q))
    X = sparse.csr_matrix((vals, (rows, cols)), shape=(n, len(cards)))
    X = normalize(X.multiply(idf).tocsr())
    result.idf = {c: round(float(v), 4) for c, v in zip(cards, idf, strict=True)}

    # 2. Fine variants with HDBSCAN on a dense summary
    dims = min(params.svd_dims, len(cards) - 1, n - 1)
    Z = X.toarray() if dims < 2 else TruncatedSVD(dims, random_state=0).fit_transform(X)
    Z = normalize(Z)
    labels = (
        HDBSCAN(min_cluster_size=params.cluster_size(n), min_samples=params.min_samples, copy=True)
        .fit(Z)
        .labels_
    )
    variants = sorted(int(v) for v in set(labels) if v >= 0)
    result.variants = len(variants)
    if not variants:
        return result

    # 3. Merge close variants into archetypes
    arch = np.full(n, -1)
    if len(variants) == 1:
        arch[labels == variants[0]] = 0
    else:
        centres = normalize(np.vstack([Z[labels == v].mean(0) for v in variants]))
        merged = AgglomerativeClustering(
            n_clusters=None, metric="cosine", linkage="average",
            distance_threshold=params.merge_distance,
        ).fit(centres).labels_  # fmt: skip
        for v, a in zip(variants, merged, strict=True):
            arch[labels == v] = a
    n_arch = int(arch.max()) + 1

    # Centroids in the card space (so new decks can be placed without numpy)
    C = normalize(np.vstack([np.asarray(X[arch == a].mean(0)) for a in range(n_arch)]))
    sims = np.asarray(X @ C.T)
    own = np.array([sims[i, a] if a >= 0 else 0.0 for i, a in enumerate(arch)])
    floor = np.array(
        [min(params.join_similarity, np.percentile(own[arch == a], params.join_percentile))
         for a in range(n_arch)]
    )  # fmt: skip

    # 4. Unlabelled decks join their nearest archetype if they are typical enough for it
    nearest = sims.argmax(1)
    best = sims.max(1)
    join = (arch < 0) & (best >= floor[nearest])
    arch[join] = nearest[join]
    own[join] = best[join]

    # Names, signatures and members
    played = (X > 0).astype(np.float64)
    overall = np.asarray(played.mean(0)).ravel()
    order = sorted(range(n_arch), key=lambda a: -(arch == a).sum())
    index = {a: k for k, a in enumerate(order)}
    style_feats = []  # per archetype, for the playstyles below
    for a in order:
        mask = arch == a
        share_in = np.asarray(played[mask].mean(0)).ravel()
        typical = share_in * (share_in - overall)
        top = [j for j in np.argsort(-typical) if typical[j] > 0][:SIGNATURE_SIZE]
        signature = [
            {"oracle_id": cards[j], "share": round(float(share_in[j]), 3),
             "overall": round(float(overall[j]), 3)}
            for j in top
        ]  # fmt: skip
        member_decks = [decks[ids[i]] for i in np.flatnonzero(mask)]
        colors = archetype_colors(member_decks, feats)
        style_feats.append(playstyle.mean_features(member_decks, feats))
        weights = C[a]
        keep = np.argsort(-weights)[:CENTROID_SIZE]
        result.archetypes.append(
            Archetype(
                label="",  # named below, once the playstyles are known
                colors=colors,
                decks=int(mask.sum()),
                share=round(float(mask.mean()), 4),
                min_similarity=round(float(floor[a]), 4),
                signature=signature,
                centroid={cards[j]: round(float(weights[j]), 5) for j in keep if weights[j] > 0},
            )
        )
    # Playstyles compare each archetype with the format's others, then names follow
    result.style_scale = playstyle.scale(style_feats)
    for a, f in zip(result.archetypes, style_feats, strict=True):
        a.playstyle = playstyle.classify(f, result.style_scale)[0]
    name_archetypes(result.archetypes, feats)
    for i, deck_id in enumerate(ids):
        if arch[i] >= 0:
            result.members[deck_id] = (index[int(arch[i])], round(float(own[i]), 4))
    return result


def archetype_colors(decks: list[Deck], feats: CardFeatures) -> str:
    """Colours of the spells the decks play (copies weighted), in WUBRG order."""
    counts = dict.fromkeys(WUBRG, 0)
    total = 0
    for deck in decks:
        for c, q in deck.items():
            if feats.is_land(c):
                continue
            colors = (feats.info.get(c) or {}).get("colors") or []
            for col in colors:
                if col in counts:
                    counts[col] += q
            total += q if colors else 0
    return "".join(c for c in WUBRG if total and counts[c] / total >= COLOR_SHARE)


def label_cards(signature: list[str], feats: CardFeatures, n: int = 2) -> list[str]:
    """The n most typical spells (or cards, for a deck of lands) that name an archetype."""
    return [c for c in signature if not feats.is_land(c)][:n] or signature[:n]


def archetype_label(
    colors: str, signature: list[str], feats: CardFeatures, style: str = "", cards: int = 1
) -> str:
    """'{colours} {most typical spell} {playstyle}', e.g. 'Selesnya Aven Interrupter
    Midrange'. With cards=2 the second most typical spell is added, to tell apart two
    archetypes that would otherwise share a name."""
    picks = [feats.name(c).split(" // ")[0] for c in label_cards(signature, feats, cards)]
    return f"{COLOR_NAMES.get(colors, colors)} {', '.join(picks)} {style}".strip()


def name_archetypes(archetypes: list[Archetype], feats: CardFeatures) -> None:
    """Name every archetype, using two cards where one would give two the same name."""
    for a in archetypes:
        a.label = archetype_label(a.colors, [s["oracle_id"] for s in a.signature], feats,
                                  a.playstyle)  # fmt: skip
    counts: dict[str, int] = {}
    for a in archetypes:
        counts[a.label] = counts.get(a.label, 0) + 1
    for a in archetypes:
        if counts[a.label] > 1:
            a.label = archetype_label(a.colors, [s["oracle_id"] for s in a.signature], feats,
                                      a.playstyle, cards=2)  # fmt: skip


# Storing and reading back ------------------------------------------------------------------


def save(conn: sqlite3.Connection, result: BuildResult) -> None:
    """Replace the format's archetypes and deck assignments with this build."""
    with conn:
        conn.execute("DELETE FROM meta_archetype_models WHERE format = ?", (result.fmt,))
        if not result.archetypes:
            return
        conn.execute(
            "INSERT INTO meta_archetype_models (format, built_at, decks, params, idf, "
            "style_scale) VALUES (?, ?, ?, ?, ?, ?)",
            (result.fmt, datetime.now(timezone.utc).isoformat(timespec="seconds"),
             result.decks, json.dumps(result.params.__dict__), json.dumps(result.idf),
             json.dumps(result.style_scale)),
        )  # fmt: skip
        for a in result.archetypes:
            a.id = conn.execute(
                "INSERT INTO meta_archetypes (format, label, colors, decks, share, min_similarity, "
                "signature, centroid, playstyle) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (result.fmt, a.label, a.colors, a.decks, a.share, a.min_similarity,
                 json.dumps(a.signature), json.dumps(a.centroid), a.playstyle),
            ).lastrowid  # fmt: skip
        conn.executemany(
            "INSERT INTO meta_deck_archetypes (deck_id, archetype_id, similarity) VALUES (?, ?, ?)",
            [(d, result.archetypes[k].id, s) for d, (k, s) in result.members.items()],
        )


@dataclass
class ArchetypeModel:
    """A format's stored archetypes, for placing any deck (a user's, too) among them."""

    fmt: str
    built_at: str
    idf: dict[str, float]
    archetypes: list[Archetype]
    basics: frozenset = frozenset()
    style_scale: dict[str, list[float]] = field(default_factory=dict)

    @classmethod
    def load(cls, conn: sqlite3.Connection, fmt: str) -> ArchetypeModel | None:
        row = conn.execute(
            "SELECT * FROM meta_archetype_models WHERE format = ?", (fmt,)
        ).fetchone()
        if row is None:
            return None
        archetypes = [
            Archetype(
                id=r["id"], label=r["label"], colors=r["colors"], decks=r["decks"],
                share=r["share"], min_similarity=r["min_similarity"],
                signature=json.loads(r["signature"]), centroid=json.loads(r["centroid"]),
                playstyle=r["playstyle"],
            )
            for r in conn.execute(
                "SELECT * FROM meta_archetypes WHERE format = ? ORDER BY decks DESC", (fmt,)
            )
        ]  # fmt: skip
        basics = frozenset(
            r[0] for r in conn.execute("SELECT oracle_id FROM cards WHERE type_line LIKE 'Basic%'")
        )
        scale = json.loads(row["style_scale"]) if row["style_scale"] else {}
        return cls(fmt, row["built_at"], json.loads(row["idf"]), archetypes, basics, scale)

    def match(self, deck: Deck, top: int = 3) -> list[tuple[Archetype, float]]:
        """The closest archetypes, most similar first, with cosine similarity (0 to 1)."""
        vec = deck_vector(deck, self.idf, self.basics)
        scored = [(a, round(cosine(vec, a.centroid), 3)) for a in self.archetypes]
        return sorted(scored, key=lambda s: -s[1])[:top]


def relabel(conn: sqlite3.Connection, fmt: str) -> list[Archetype]:
    """Recompute playstyles and names of the stored archetypes without clustering again
    (seconds instead of minutes; deck assignments and ids stay as they are)."""
    model = ArchetypeModel.load(conn, fmt)
    if model is None:
        return []
    decks = load_decks(conn, fmt)
    members: dict[int, list[Deck]] = {}
    for deck_id, a in deck_archetypes(conn, fmt).items():
        if deck_id in decks:
            members.setdefault(a, []).append(decks[deck_id])
    feats = CardFeatures(conn, {c for ds in members.values() for d in ds for c in d})
    feats.add(conn, {s["oracle_id"] for a in model.archetypes for s in a.signature})
    style_feats = [playstyle.mean_features(members.get(a.id, []), feats) for a in model.archetypes]
    style_scale = playstyle.scale([f for f in style_feats if f])
    for a, f in zip(model.archetypes, style_feats, strict=True):
        a.playstyle = playstyle.classify(f, style_scale)[0] if f else "Midrange"
    name_archetypes(model.archetypes, feats)
    with conn:
        conn.executemany(
            "UPDATE meta_archetypes SET label = ?, playstyle = ? WHERE id = ?",
            [(a.label, a.playstyle, a.id) for a in model.archetypes],
        )
        conn.execute(
            "UPDATE meta_archetype_models SET style_scale = ? WHERE format = ?",
            (json.dumps(style_scale), fmt),
        )
    return model.archetypes


def deck_archetypes(conn: sqlite3.Connection, fmt: str) -> dict[int, int]:
    """{deck_id: archetype_id} for the format's clustered decks."""
    q = """SELECT da.deck_id, da.archetype_id FROM meta_deck_archetypes da
           JOIN meta_archetypes a ON a.id = da.archetype_id WHERE a.format = ?"""
    return {r[0]: r[1] for r in conn.execute(q, (fmt,))}
