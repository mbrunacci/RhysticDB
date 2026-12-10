"""Card embeddings and the balance between competitive and on-theme suggestions.

Every card legal in a format gets a content vector, what the card *is*: its rules text
(words and word pairs, its own name replaced by "cardname", reminder text dropped), its types
and creature types ("Cat"), its keywords and its Scryfall Tagger tags (tracked by id). TF-IDF
weighs each feature by how rare it is, so "Cat" or "+1/+1 counters" count for more than
"creature". Cards no tournament deck plays get one too, which is what niche decks need.

A deck's *theme* is the average content vector of its spells. A card is on-theme when its
vector points the same way (cosine similarity). Suggestions blend two rankings:
- competitive fit: average NPMI with the deck's cards (cooccurrence.py), what tournament
  decks play together with cards like yours;
- theme: closeness to the deck's theme.
Each side is turned into log(N / rank) before blending, so the balance means what it says:
at 50/50 a card ranked 30th on both sides beats one ranked 1st on one and 2000th on the other.

We also tried item2vec (PPMI + truncated SVD over the co-play counts, with a ridge regression
from content to predict vectors for unplayed cards). It lost to plain NPMI on the hide-cards
test (pioneer recall@10 0.43 vs 0.88) and barely found never-played cards (0.005), so it was
dropped; see docs/METAGAME.md.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Iterable

import numpy as np
from scipy import sparse
from scipy.stats import rankdata
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.preprocessing import normalize

from rhysticdb.analysis.cooccurrence import CoOccurrence

TOKEN = re.compile(r"[+-]?(?:\d+|x)/[+-]?(?:\d+|x)|\{[^}]+\}|[a-z][a-z'-]*")  # +1/+1, {G}, words
REMINDER = re.compile(r"\([^)]*\)")
STOP = frozenset(
    "a an the of to and or it its is are be as at by for from in on that this with".split()
)
# How much each view of the card counts in its content vector.
BLOCK_WEIGHTS = {"text": 1.0, "types": 0.8, "tags": 1.0}
# Too broad to describe a theme ("Creature"), still part of the vectors.
BROAD_TYPES = "Creature Instant Sorcery Artifact Enchantment Land Legendary Planeswalker Battle"
BROAD = {f"type:{t}" for t in (BROAD_TYPES + " Kindred Tribal Basic Snow World").split()}


def card_text(card: dict) -> str:
    """Rules text, lower case, without reminder text, the card's own name(s) as 'cardname'."""
    text = REMINDER.sub(" ", card.get("oracle_text") or "")
    names = [card.get("name") or ""] + (card.get("name") or "").split(" // ")
    for n in sorted({n for n in names if n}, key=len, reverse=True):
        text = text.replace(n, "cardname")
        first = n.split(",")[0]  # "Arahbo, the First Fang" is called "Arahbo" in its text
        if len(first) >= 4 and first != n:
            text = text.replace(first, "cardname")
    return text.lower()


def text_features(card: dict) -> list[str]:
    words = [w for w in TOKEN.findall(card_text(card)) if w not in STOP]
    return words + [f"{a} {b}" for a, b in zip(words, words[1:], strict=False)]


def type_features(card: dict) -> list[str]:
    """Card types, supertypes and subtypes of the front face (creature types matter most)."""
    front = (card.get("type_line") or "").split(" // ")[0]
    words = front.replace("—", " ").split()
    return [f"type:{w}" for w in words] + [f"kw:{k}" for k in card.get("keywords") or []]


def _identity(features: list[str]) -> list[str]:
    return features


def scale(values: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """Scores on a common scale among the cards in `mask`: log(N / rank), so the best card
    gets log(N), the 20th best log(N / 20) and a middling card about log(2). Blending two
    such scores multiplies ranks. Ties share their average rank. Cards outside `mask`: 0."""
    out = np.zeros(len(values))
    pool = values[mask]
    if pool.size:
        out[mask] = np.log(pool.size / rankdata(-pool, method="average"))
    return out


class CardSpace:
    """TF-IDF content vectors (rows normalised to length 1) for a pool of cards."""

    def __init__(self, ids: list[str], matrix: sparse.csr_matrix, keys: list[str],
                 names: list[str]):  # fmt: skip
        self.ids = ids
        self.index = {oid: i for i, oid in enumerate(ids)}
        self.matrix = matrix
        self.keys = keys  # raw feature keys ("type:Cat", "tag:<id>", "+1/+1 counter")
        self.names = names  # readable feature names, for explanations
        self.broad = np.array([k in BROAD for k in keys], dtype=bool)

    @classmethod
    def build(
        cls,
        cards: dict[str, dict],
        tags: dict[str, set[str]],
        tag_labels: dict[str, str],
        min_df: int = 3,
    ) -> CardSpace:
        ids = sorted(cards)
        docs = {
            "text": [text_features(cards[i]) for i in ids],
            "types": [type_features(cards[i]) for i in ids],
            "tags": [[f"tag:{t}" for t in sorted(tags.get(i, ()))] for i in ids],
        }
        blocks, keys = [], []
        for block, rows in docs.items():
            vec = TfidfVectorizer(analyzer=_identity, min_df=min_df, sublinear_tf=True,
                                  lowercase=False)  # fmt: skip
            try:
                m = vec.fit_transform(rows)
            except ValueError:  # no feature reaches min_df (tiny pools in tests)
                continue
            blocks.append(normalize(m) * BLOCK_WEIGHTS[block])
            keys += list(vec.get_feature_names_out())
        if blocks:
            matrix = normalize(sparse.hstack(blocks).tocsr())
        else:
            matrix = sparse.csr_matrix((len(ids), 0))
        return cls(ids, matrix, keys, [_readable(k, tag_labels) for k in keys])

    # Theme -------------------------------------------------------------------------------

    def centroid(self, weights: dict[str, float]) -> np.ndarray | None:
        """The weighted average of some cards' content vectors, normalised (None: no data)."""
        rows = [(self.index[c], w) for c, w in weights.items() if c in self.index and w > 0]
        if not rows:
            return None
        idx, w = zip(*rows, strict=True)
        v = np.asarray(self.matrix[list(idx)].T @ np.asarray(w, dtype=float)).ravel()
        n = np.linalg.norm(v)
        return v / n if n else None

    def theme(self, deck: dict[str, int], is_land: Callable[[str], bool]) -> np.ndarray | None:
        """The deck's theme: the average content of its spells (lands say little about it),
        each card weighted by the square root of its copies."""
        return self.centroid({c: math.sqrt(q) for c, q in deck.items() if not is_land(c)})

    def theme_scores(self, deck: dict[str, int], is_land) -> dict[str, float]:
        """How on-theme each spell of the deck is: cosine similarity with the theme of the
        *other* spells (leaving the card out, so a 4-of doesn't make itself the theme)."""
        spells = {c: math.sqrt(q) for c, q in deck.items() if not is_land(c) and c in self.index}
        out = {}
        for c in spells:
            rest = self.centroid({o: w for o, w in spells.items() if o != c})
            if rest is not None:
                row = self.matrix[self.index[c]]
                out[c] = round(float(row.data @ rest[row.indices]), 3)
        return out

    def similarity(self, centroid: np.ndarray) -> np.ndarray:
        """Cosine similarity of every card in the pool with a centroid."""
        return np.asarray(self.matrix @ centroid).ravel()

    def top_features(self, centroid: np.ndarray, n: int = 8) -> list[str]:
        """The theme in words: its strongest features, without broad card types."""
        weights = np.where(self.broad, 0.0, centroid)
        order = np.argsort(-weights)[: n * 3]
        return _unique([self.names[i] for i in order if weights[i] > 0])[:n]

    def theme_tags(self, centroid: np.ndarray, n: int = 10) -> set[str]:
        """Ids of the tags that weigh most in a theme."""
        tags = [(centroid[i], k[4:]) for i, k in enumerate(self.keys) if k.startswith("tag:")]
        return {t for w, t in sorted(tags, reverse=True)[:n] if w > 0}

    def shared(self, oid: str, centroid: np.ndarray, n: int = 3) -> list[str]:
        """The features that make a card close to the centroid, strongest first."""
        i = self.index.get(oid)
        if i is None:
            return []
        row = self.matrix[i]
        contrib = np.where(self.broad[row.indices], 0.0, row.data * centroid[row.indices])
        order = np.argsort(-contrib)
        return _unique([self.names[row.indices[j]] for j in order if contrib[j] > 0])[:n]

    # Competitive fit ---------------------------------------------------------------------

    def cooc_fit(self, cooc: CoOccurrence, deck: Iterable[str], min_decks: int = 3) -> np.ndarray:
        """Every pool card's average NPMI with the deck's cards (what CoOccurrence.recommend
        ranks by), 0 for cards without data: the competitive side of a suggestion."""
        cards = set(deck)
        out = np.zeros(len(self.ids))
        for d in cards:
            for c, nab in cooc.partners.get(d, {}).items():
                i = self.index.get(c)
                if i is None or nab < cooc.min_together or cooc.count[c] < min_decks:
                    continue
                v = cooc.npmi(c, d)
                if v is not None:
                    out[i] += v
        return out / max(len(cards), 1)

    def blend(
        self,
        fit: np.ndarray,
        theme: np.ndarray | None,
        mask: np.ndarray,
        weight: float,
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Blended scores (-inf outside `mask`), plus each side's scaled score."""
        f = scale(fit, mask)
        t = scale(self.similarity(theme), mask) if theme is not None else np.zeros(len(fit))
        return np.where(mask, (1 - weight) * f + weight * t, -np.inf), f, t


def _readable(key: str, tag_labels: dict[str, str]) -> str:
    if key.startswith("tag:"):
        return tag_labels.get(key[4:], key[4:])
    if key.startswith(("type:", "kw:")):
        return key.split(":", 1)[1]
    return f'"{key}"'


def _unique(items: Iterable[str]) -> list[str]:
    return list(dict.fromkeys(items))
