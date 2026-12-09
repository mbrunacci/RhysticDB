"""Win rates from tournament matches: archetypes, matchups and cards within an archetype.

Rules, in line with docs/PLAN.md:
  * Swiss rounds only (top-cut matches are flagged `is_playoff` and left out: only good decks
    reach them, which would flatter those decks).
  * A draw is half a win.
  * Only matches where both decks have an archetype count (see analysis/archetypes.py).
  * Mirror matches say nothing about an archetype against the field, so archetype win rates
    leave them out; card win rates keep them (one side's choice of cards still matters).

Small samples are noisy, so every number is pulled towards a sensible default
(Bayesian shrinkage, a Beta prior worth `k` games):
  * archetype strength: a Bradley-Terry model, which also accounts for who each archetype
    happened to play. Each archetype starts with `prior_games` (20) virtual games at 50%, so
    an archetype needs a few hundred games before its estimate moves far from 50%.
  * matchup A vs B: the raw result, pulled towards what Bradley-Terry predicts for the pair.
  * card within an archetype: how much better or worse the archetype's decks with the card did
    than the archetype did *in the same month*, against the decks without it. Comparing within
    the month matters: after a ban an archetype's win rate shifts, and the cards it played
    before and after would otherwise take the credit or the blame. Pulled towards 0.

Intervals are 95% (Wilson for raw rates, normal approximation for shrunk ones). The archive
behind most of this stopped in June 2025, so bans since then are not reflected.
"""

from __future__ import annotations

import math
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field

Z95 = 1.96


@dataclass
class Record:
    wins: int = 0
    losses: int = 0
    draws: int = 0

    @property
    def games(self) -> int:
        return self.wins + self.losses + self.draws

    @property
    def score(self) -> float:
        return self.wins + 0.5 * self.draws

    @property
    def rate(self) -> float | None:
        return self.score / self.games if self.games else None

    def add(self, score: float) -> None:
        if score == 1:
            self.wins += 1
        elif score == 0:
            self.losses += 1
        else:
            self.draws += 1


def wilson(rate: float | None, n: int) -> tuple[float, float] | None:
    """95% Wilson score interval for a rate seen over n games."""
    if rate is None or n == 0:
        return None
    denom = 1 + Z95**2 / n
    centre = (rate + Z95**2 / (2 * n)) / denom
    half = Z95 * math.sqrt(rate * (1 - rate) / n + Z95**2 / (4 * n * n)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


def shrink(score: float, games: int, prior: float, k: float) -> tuple[float, float]:
    """Posterior mean and standard error of a rate with a Beta prior worth k games."""
    p = (score + k * prior) / (games + k)
    return p, math.sqrt(p * (1 - p) / (games + k + 1))


@dataclass
class Match:
    deck_a: int
    deck_b: int
    arch_a: int
    arch_b: int
    score_a: float  # 1 win, 0.5 draw, 0 loss for deck a
    month: str = ""  # YYYY-MM of the event


def load_matches(conn: sqlite3.Connection, fmt: str, since: str | None = None) -> list[Match]:
    """Swiss matches of the format where both decks have an archetype."""
    q = """SELECT m.deck_a, m.deck_b, aa.archetype_id AS arch_a, ab.archetype_id AS arch_b,
                  m.result, substr(e.start_date, 1, 7) AS month
           FROM meta_matches m
           JOIN meta_events e ON e.id = m.event_id
           JOIN meta_deck_archetypes aa ON aa.deck_id = m.deck_a
           JOIN meta_deck_archetypes ab ON ab.deck_id = m.deck_b
           WHERE e.format = ? AND m.is_playoff = 0 AND (? IS NULL OR e.start_date >= ?)"""
    score = {"a": 1.0, "b": 0.0, "draw": 0.5}
    return [
        Match(
            r["deck_a"], r["deck_b"], r["arch_a"], r["arch_b"], score[r["result"]], r["month"] or ""
        )  # fmt: skip
        for r in conn.execute(q, (fmt, since, since))
    ]


def bradley_terry(
    matches: list[Match], prior_games: float = 20.0, iterations: int = 500
) -> dict[int, float]:
    """Strength per archetype (geometric mean 1): P(a beats b) = s_a / (s_a + s_b).
    Fitted with the MM algorithm (Hunter 2004); draws count as half a win for each side, and
    `prior_games` virtual games at 50% against an average opponent keep small archetypes
    from running off to extremes. Mirror matches are left out."""
    wins: dict[int, float] = defaultdict(float)
    games: dict[tuple[int, int], int] = defaultdict(int)
    for m in matches:
        if m.arch_a == m.arch_b:
            continue
        wins[m.arch_a] += m.score_a
        wins[m.arch_b] += 1 - m.score_a
        games[(m.arch_a, m.arch_b)] += 1
        games[(m.arch_b, m.arch_a)] += 1
    ids = sorted(wins)
    opponents: dict[int, list[tuple[int, int]]] = defaultdict(list)
    for (a, b), n in games.items():
        opponents[a].append((b, n))
    s = dict.fromkeys(ids, 1.0)
    for _ in range(iterations):
        new = {}
        for i in ids:
            denom = sum(n / (s[i] + s[j]) for j, n in opponents[i])
            denom += prior_games / (s[i] + 1.0)  # virtual games against strength 1
            new[i] = (wins[i] + prior_games / 2) / denom
        log_mean = sum(math.log(v) for v in new.values()) / len(new)
        new = {i: v / math.exp(log_mean) for i, v in new.items()}
        done = max(abs(new[i] - s[i]) for i in ids) < 1e-9
        s = new
        if done:
            break
    return s


def p_beats(s: dict[int, float], a: int, b: int) -> float:
    return s[a] / (s[a] + s[b])


@dataclass
class WinRates:
    """Everything win-rate related for one format, computed once from its matches."""

    matches: list[Match]
    records: dict[int, Record]  # archetype -> non-mirror record
    strength: dict[int, float]
    field: dict[int, float]  # archetype -> share of non-mirror match appearances
    pairs: dict[tuple[int, int], Record]  # (a, b) -> a's record against b
    deck_records: dict[int, Record] = field(default_factory=dict)  # deck -> record, mirrors too
    deck_archetype: dict[int, int] = field(default_factory=dict)
    deck_month: dict[int, str] = field(default_factory=dict)

    @classmethod
    def build(cls, matches: list[Match], prior_games: float = 20.0) -> WinRates:
        records: dict[int, Record] = defaultdict(Record)
        pairs: dict[tuple[int, int], Record] = defaultdict(Record)
        decks: dict[int, Record] = defaultdict(Record)
        deck_arch, deck_month = {}, {}
        for m in matches:
            deck_month[m.deck_a] = deck_month[m.deck_b] = m.month
            decks[m.deck_a].add(m.score_a)
            decks[m.deck_b].add(1 - m.score_a)
            deck_arch[m.deck_a], deck_arch[m.deck_b] = m.arch_a, m.arch_b
            if m.arch_a == m.arch_b:
                continue
            records[m.arch_a].add(m.score_a)
            records[m.arch_b].add(1 - m.score_a)
            pairs[(m.arch_a, m.arch_b)].add(m.score_a)
            pairs[(m.arch_b, m.arch_a)].add(1 - m.score_a)
        total = sum(r.games for r in records.values())
        field_share = {a: r.games / total for a, r in records.items()} if total else {}
        strength = bradley_terry(matches, prior_games) if records else {}
        return cls(matches, dict(records), strength, field_share, dict(pairs), dict(decks),
                   deck_arch, deck_month)  # fmt: skip

    def expected(self, a: int) -> float | None:
        """Bradley-Terry win rate of archetype a against the field as it was."""
        if a not in self.strength:
            return None
        others = {b: w for b, w in self.field.items() if b != a}
        total = sum(others.values())
        if not total:
            return None
        return sum(w * p_beats(self.strength, a, b) for b, w in others.items()) / total

    def archetype(self, a: int) -> dict | None:
        rec = self.records.get(a)
        if rec is None:
            return None
        return {
            "games": rec.games, "wins": rec.wins, "losses": rec.losses, "draws": rec.draws,
            "win_rate": _r(rec.rate), "interval": _ri(wilson(rec.rate, rec.games)),
            "expected": _r(self.expected(a)), "field_share": _r(self.field.get(a)),
        }  # fmt: skip

    def matchup(self, a: int, b: int, k: float = 10) -> dict | None:
        """a's win rate against b: the raw record pulled towards Bradley-Terry's prediction."""
        if a == b or a not in self.strength or b not in self.strength:
            return None
        rec = self.pairs.get((a, b), Record())
        predicted = p_beats(self.strength, a, b)
        p, se = shrink(rec.score, rec.games, predicted, k)
        return {
            "games": rec.games, "raw": _r(rec.rate), "predicted": _r(predicted),
            "win_rate": _r(p), "interval": _ri((max(0, p - Z95 * se), min(1, p + Z95 * se))),
        }  # fmt: skip

    def cards(
        self,
        archetype: int,
        decks: dict[int, dict[str, int]],
        k: float = 20,
        min_share: float = 0.05,
        max_share: float = 0.95,
        min_games: int = 30,
    ) -> list[dict]:
        """Cards of an archetype's decks and how its decks did with them. `difference` is the
        month-adjusted win rate of decks with the card minus that of decks without it (in
        win-rate points, pulled towards 0); `with` and `without` are the plain rates. Cards
        almost every (or almost no) deck of the archetype plays are left out: there is
        nothing to compare them with."""
        members = [d for d, a in self.deck_archetype.items() if a == archetype and d in decks]
        if not members:
            return []
        monthly: dict[str, Record] = defaultdict(Record)
        total = Record()
        for d in members:
            r = self.deck_records[d]
            for rec in (monthly[self.deck_month.get(d, "")], total):
                rec.wins += r.wins
                rec.losses += r.losses
                rec.draws += r.draws
        if not total.games:
            return []
        base = total.rate
        # residual: how much better than its archetype that month a deck scored
        residual = {
            d: self.deck_records[d].score
            - self.deck_records[d].games * monthly[self.deck_month.get(d, "")].rate
            for d in members
        }
        all_res = sum(residual.values())
        stats: dict[str, list[float]] = defaultdict(lambda: [0, 0.0, 0, 0.0])
        for d in members:
            r = self.deck_records[d]
            for c in decks[d]:
                st = stats[c]  # decks, score, games, residual
                st[0] += 1
                st[1] += r.score
                st[2] += r.games
                st[3] += residual[d]
        out = []
        sd = math.sqrt(base * (1 - base))
        for c, (n_decks, score, games, res) in stats.items():
            share = n_decks / len(members)
            rest = total.games - games
            if not (min_share <= share <= max_share) or games < min_games or rest < min_games:
                continue
            diff = res / (games + k) - (all_res - res) / (rest + k)
            se = sd * math.sqrt(1 / (games + k) + 1 / (rest + k))
            out.append({
                "oracle_id": c, "decks": n_decks, "share": _r(share), "games": games,
                "with": _r(score / games), "without": _r((total.score - score) / rest),
                "difference": _r(diff), "interval": _ri((diff - Z95 * se, diff + Z95 * se)),
            })  # fmt: skip
        return sorted(out, key=lambda x: -x["difference"])


def _r(v: float | None) -> float | None:
    return None if v is None else round(v, 4)


def _ri(v: tuple[float, float] | None) -> list[float] | None:
    return None if v is None else [round(v[0], 4), round(v[1], 4)]
