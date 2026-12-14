"""Writes notebooks/playstyles.ipynb (without outputs).

The notebook is generated from this script so its code stays reviewable in plain Python.
Edit the cells here, then run from backend/:

    uv run python ../notebooks/build_playstyles.py
"""

from pathlib import Path

import nbformat as nbf

md = nbf.v4.new_markdown_cell
code = nbf.v4.new_code_cell

cells = [
    md("""# How RhysticDB decides a deck's playstyle

The app calls every deck and archetype **Aggro, Midrange, Control, Ramp or Combo**. No data
source tells us these labels, so `analysis/playstyle.py` works them out with hand-written rules.
There is no trained model: every decision can be traced back to single cards, and this notebook
does that.

**The short version**

1. **Measure** the main deck: eight numbers from the mana curve, the card types and Scryfall's
   card tags, per 60 cards.
2. **Compare** each number with the format's archetypes. The result is a *z-score*: 0 is
   typical, +1 is one standard deviation above, -2 is two below.
3. **Score**: combine the z-scores into an Aggro, Control, Ramp and Combo score.
4. **Decide** with three checks, in order: Ramp, then Combo, then Aggro or Control. If none
   passes, the deck is Midrange.

**Contents**

1. One deck, step by step
2. The eight measurements, and the cards behind them
3. The mana curve
4. The tags
5. From numbers to z-scores
6. From z-scores to scores
7. The decision
8. Every archetype and its deciding factor
9. Which measurements matter most?
10. Do single decks agree with their archetype?
11. Where the rules go wrong
12. Tags the rules don't use
13. Your own decks

**Run it** from `backend/` with `uv run jupyter lab ../notebooks/playstyles.ipynb`, or pick the
"RhysticDB" kernel in VS Code. It needs imported tournaments and archetypes (see
`docs/METAGAME.md`). Charts are interactive: hover for details.

**Data sources.** Mostly the MTGODecklistCache archive, which stops in June 2025 (local analysis
only: don't publish these numbers or charts). Data provided by
[TopDeck.gg](https://topdeck.gg) for recent events."""),
    code("""from __future__ import annotations

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import plotly.io as pio
from IPython.display import Markdown, display
from plotly.subplots import make_subplots
from scipy import sparse

from rhysticdb import db
from rhysticdb.analysis import playstyle as ps
from rhysticdb.analysis.archetypes import ArchetypeModel
from rhysticdb.analysis.features import CardFeatures
from rhysticdb.config import settings
from rhysticdb.decks.stats import CURVE_BUCKETS, front_type
from rhysticdb.meta.importer import load_decks
from rhysticdb.meta.schema import init_meta

FORMAT = "pioneer"     # any format with archetypes: pioneer, modern...
EXAMPLE_DECK_ID = 1    # a deck from the app's library (the id in the URL, #/c/1)

conn = db.connect(settings.db_path)
init_meta(conn)
pd.set_option("display.max_colwidth", 120)
pd.set_option("display.max_rows", 120)

# Chart look. Each style keeps one colour and one marker shape everywhere.
pio.renderers.default = "plotly_mimetype+notebook_connected"
COLOR = dict(zip(ps.STYLES, ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac"]))
SYMBOL = dict(zip(ps.STYLES, ["circle", "square", "diamond", "triangle-up", "x"]))
BLUE, ORANGE, GREY, TEXT, MUTED = "#257de0", "#f47230", "#b4b4b4", "#191919", "#666666"
DIVERGING = [[0, "#d9541e"], [0.5, "#f2f2f2"], [1, "#1f6fcb"]]  # below, typical, above
pio.templates["rhystic"] = go.layout.Template(layout=dict(
    font=dict(family="system-ui, Segoe UI, sans-serif", size=13, color=TEXT),
    xaxis=dict(gridcolor="#ececec", linecolor="#c8c8c8", zeroline=False),
    yaxis=dict(gridcolor="#ececec", linecolor="#c8c8c8", zeroline=False),
    hoverlabel=dict(bgcolor="white", font_size=12),
    legend=dict(orientation="h", y=1.02, yanchor="bottom", x=0, title_text=""),
    margin=dict(l=60, r=30, t=90, b=50), bargap=0.15,
))
pio.templates.default = "plotly_white+rhystic"

FEATURES = list(ps.FEATURES)
NICE = {
    "mv": "Average mana value", "creatures": "Creatures", "cheap": "Cheap spells (0 to 2 mana)",
    "interaction": "Interaction", "draw": "Card advantage", "ramp": "Ramp", "burn": "Burn",
    "combo": "Combo pieces",
}
ys = [NICE[f] for f in FEATURES]"""),
    code("""# Load the tournament decks, the archetypes and what we know about each card.
decks = load_decks(conn, FORMAT)
model = ArchetypeModel.load(conn, FORMAT)
assert model and model.style_scale, f"No archetypes for {FORMAT}: see docs/METAGAME.md"
SCALE = model.style_scale  # {measurement: [mean, standard deviation]} over the archetypes
archs = {a.id: a for a in model.archetypes}


def short(label: str, n: int = 38) -> str:
    return label if len(label) <= n else label[: n - 3] + "..."


my_decks = {r["id"]: dict(r) for r in conn.execute(
    "SELECT id, name, format FROM collections WHERE kind = 'deck'")}
for d in my_decks.values():
    d["cards"] = {r[0]: r[1] for r in conn.execute(
        "SELECT oracle_id, SUM(quantity) FROM collection_cards "
        "WHERE collection_id = ? AND board = 'main' GROUP BY oracle_id", (d["id"],))}
assert my_decks.get(EXAMPLE_DECK_ID, {}).get("cards"), "EXAMPLE_DECK_ID: pick a deck with cards"
example = my_decks[EXAMPLE_DECK_ID]

card_ids = sorted({c for d in decks.values() for c in d}
                  | {c for d in my_decks.values() for c in d["cards"]})
feats = CardFeatures(conn, card_ids)
print(f"{len(decks):,} {FORMAT} main decks, {len(archs)} archetypes, {len(card_ids):,} cards")
print(f"Example deck: {example['name']} ({example['format']})")
if example["format"] != FORMAT:
    print(f"Note: it will be judged against {FORMAT} here, not its own format.")"""),
    md("""### Splitting the measurements up per card

The app measures whole decks. To see *which cards* cause a result, the next cell works out what
one copy of each card adds to each measurement. The checks at the end confirm that adding the
cards up gives exactly what the app computes, so what follows is the real logic."""),
    code("""LINEAR = [f for f in FEATURES if f != "mv"]  # sums over cards; mana value is an average


def card_points(oid: str) -> dict[str, float]:
    \"\"\"What one copy of a card adds to each measurement (mirrors playstyle.features).\"\"\"
    info, tags = feats.info.get(oid) or {}, feats.tags.get(oid, set())
    burn = float(ps.BURN in tags)
    return {
        "creatures": float("Creature" in front_type(info)),
        "cheap": float(not feats.is_land(oid) and int(info.get("cmc") or 0) <= 2),
        "interaction": sum(t in tags for t in ps.INTERACTION) - 0.5 * burn,
        "draw": float(ps.CARD_ADVANTAGE in tags),
        "ramp": float(ps.RAMP in tags) - 0.5 * float(ps.MANA_DORK in tags),
        "burn": burn,
        "combo": float(sum(t in tags for t in ps.COMBO)),
    }


col = {c: i for i, c in enumerate(card_ids)}
POINTS = pd.DataFrame([card_points(c) for c in card_ids], index=card_ids)[LINEAR]
cmc = np.array([float((feats.info.get(c) or {}).get("cmc") or 0) for c in card_ids])
spell = np.array([not feats.is_land(c) for c in card_ids], dtype=float)

# Decks as a table (decks x cards), scaled to 60 cards
deck_ids = list(decks)
X = sparse.csr_matrix(
    ([q for d in deck_ids for q in decks[d].values()],
     ([i for i, d in enumerate(deck_ids) for _ in decks[d]],
      [col[c] for d in deck_ids for c in decks[d]])),
    shape=(len(deck_ids), len(card_ids)), dtype=float)
X60 = sparse.csr_matrix(sparse.diags(60 / np.asarray(X.sum(axis=1)).ravel()) @ X)

D = pd.DataFrame(X60 @ POINTS.to_numpy(), index=deck_ids, columns=LINEAR)
D["mv"] = (X @ (cmc * spell)) / np.maximum(X @ spell, 1)
D = D[FEATURES]

# Check against the app's own function
for d in deck_ids[:: max(1, len(deck_ids) // 300)]:
    real = ps.features(decks[d], feats)
    assert np.allclose([real[f] for f in FEATURES], D.loc[d]), d
print("Check passed: adding up the cards gives the same numbers as the app.")

# The average 60-card list of each archetype, and from it the archetype's measurements
member = {d: a for d, a in conn.execute("SELECT deck_id, archetype_id FROM meta_deck_archetypes")
          if a in archs}
pos = {d: i for i, d in enumerate(deck_ids)}
members = {a: [] for a in archs}
for d, a in member.items():
    if d in pos:
        members[a].append(pos[d])
AVG = pd.DataFrame({a: np.asarray(X60[ix].mean(axis=0)).ravel() for a, ix in members.items()},
                   index=card_ids).T
F = pd.DataFrame({a: D.iloc[ix].mean() for a, ix in members.items()}).T
Z = pd.DataFrame({f: (F[f] - SCALE[f][0]) / SCALE[f][1] for f in FEATURES})
STYLE = pd.Series({a: ps.classify(F.loc[a].to_dict(), SCALE)[0] for a in archs})
NAME = pd.Series({a: archs[a].label for a in archs})
BASE = pd.Series({a: NAME[a].removesuffix(" " + STYLE[a]) for a in archs})  # without the style
present = [s for s in ps.STYLES if (STYLE == s).any()]

stale = [NAME[a] for a in archs if STYLE[a] != archs[a].playstyle]
if stale:
    print("Stored labels differ from today's rules (re-run archetypes --relabel):", stale)
else:
    print("Check passed: all archetypes get the same playstyle here as in the app.")
STYLE.value_counts().reindex(ps.STYLES).rename("archetypes").to_frame().T"""),
    # ------------------------------------------------------------------ 1
    md("""## 1. One deck, step by step

The example is the deck `EXAMPLE_DECK_ID` from your library. First, what each of its cards
counts as. An empty cell means the card adds nothing to that measurement. Numbers are for all
copies in the deck; the last row rescales the sum to 60 cards."""),
    code("""ex = example["cards"]
size = sum(ex.values())
rows = []
for c, q in sorted(ex.items(), key=lambda kv: (feats.is_land(kv[0]), feats.name(kv[0]))):
    rows.append({"card": feats.name(c), "copies": q,
                 "mana value": "land" if feats.is_land(c) else f"{cmc[col[c]]:g}",
                 **{NICE[f]: POINTS.at[c, f] * q for f in LINEAR}})
table = pd.DataFrame(rows).set_index("card")
total = table[[NICE[f] for f in LINEAR]].sum() * 60 / size
table = table.astype(object).mask(table == 0, "")
table.loc["PER 60 CARDS"] = {"copies": 60, "mana value": "", **total.round(1).to_dict()}
print(f"{example['name']}: {size} cards in the main deck")
table"""),
    md("""Now compare the totals with the format. The dot is the deck, the grey line is one standard
deviation either side of the average archetype. Dots outside the line are what makes the deck
stand out."""),
    code("""ex_f = ps.features(ex, feats)
ex_z = {f: (ex_f[f] - SCALE[f][0]) / SCALE[f][1] for f in FEATURES}

fig = go.Figure()
fig.add_scatter(x=[v for f in FEATURES for v in (-1, 1, None)],
                y=[y for f in ys for y in (f, f, None)], mode="lines", name="typical range",
                line=dict(color="#d5d5d5", width=12), hoverinfo="skip")
fig.add_scatter(
    x=[ex_z[f] for f in FEATURES], y=ys, mode="markers+text", name=example["name"],
    marker=dict(size=13, color=BLUE), text=[f"{ex_z[f]:+.1f}" for f in FEATURES],
    textposition="top center",
    customdata=[[ex_f[f], SCALE[f][0], SCALE[f][1]] for f in FEATURES],
    hovertemplate="%{y}<br>this deck %{customdata[0]:.1f}<br>average archetype "
                  "%{customdata[1]:.1f}, sd %{customdata[2]:.1f}<br>z = %{x:+.2f}<extra></extra>")
fig.add_vline(x=0, line_color=MUTED, line_width=1)
fig.update_layout(title=f"{example['name']} compared with {FORMAT} archetypes",
                  xaxis_title="z-score (0 = average archetype)", height=500,
                  yaxis=dict(autorange="reversed"), margin=dict(l=200))
fig.show()

pd.DataFrame({"this deck": ex_f, "average archetype": {f: SCALE[f][0] for f in FEATURES},
              "standard deviation": {f: SCALE[f][1] for f in FEATURES},
              "z-score": ex_z}).rename(index=NICE).round(2)"""),
    md("""Each style's score is a weighted sum of those z-scores (the weights are explained in
section 6). Bars to the right push the deck towards the style, bars to the left push it away."""),
    code("""# The weights written out in playstyle.classify. The check below fails loudly if the app's
# formulas ever change, so this notebook can't silently go out of date.
WEIGHTS = pd.DataFrame({
    "Aggro": {"creatures": 1, "cheap": 1, "mv": -1, "burn": 0.5, "draw": -0.5},
    "Control": {"interaction": 1, "draw": 1, "creatures": -1, "mv": 0.5},
    "Ramp": {"ramp": 1.5, "mv": 1, "cheap": -0.5},
    "Combo": {"combo": 2, "interaction": -0.5},
}).reindex(FEATURES).fillna(0.0).T
SCORES = Z @ WEIGHTS.T
for a in archs:
    app = ps.classify(F.loc[a].to_dict(), SCALE)[1]
    assert all(abs(app[s] - SCORES.at[a, s]) < 0.011 for s in app), "formulas changed: fix WEIGHTS"


def contributions_chart(z: dict, title: str):
    fig = make_subplots(rows=1, cols=4, shared_yaxes=True, horizontal_spacing=0.03,
                        subplot_titles=[f"{s}: {sum(WEIGHTS.at[s, f] * z[f] for f in FEATURES):+.2f}"
                                        for s in WEIGHTS.index])
    for i, s in enumerate(WEIGHTS.index, start=1):
        used = [WEIGHTS.at[s, f] * z[f] if WEIGHTS.at[s, f] else None for f in FEATURES]
        fig.add_bar(
            y=ys, x=used, orientation="h", showlegend=False, row=1, col=i,
            marker_color=[BLUE if (v or 0) > 0 else ORANGE for v in used],
            text=["" if v is None else f"{v:+.1f}" for v in used], textposition="outside",
            customdata=[[z[f], WEIGHTS.at[s, f]] for f in FEATURES],
            hovertemplate="%{y}<br>z %{customdata[0]:+.2f} x weight %{customdata[1]:g} = "
                          "%{x:+.2f}<extra></extra>")
        fig.add_vline(x=0, line_color=MUTED, line_width=1, row=1, col=i)
    reach = max(1.5, *(abs(WEIGHTS.at[s, f] * z[f]) for s in WEIGHTS.index for f in FEATURES))
    fig.update_xaxes(range=[-reach * 1.5, reach * 1.5])
    fig.update_yaxes(autorange="reversed")
    fig.update_layout(title=title, height=440, margin=dict(l=200, t=110))
    fig.show()


contributions_chart(ex_z, f"What adds up to {example['name']}'s four scores")"""),
    code("""def explain(f: dict, scale=SCALE) -> tuple[str, list[str]]:
    \"\"\"The style of a deck and, in words, how each check went.\"\"\"
    style, sc = ps.classify(f, scale)
    z = {k: (f[k] - scale[k][0]) / scale[k][1] for k in FEATURES}

    def yes(ok):
        return "**yes**" if ok else "no"

    top = max(sc, key=sc.get)
    r1, r2 = sc["Ramp"] >= ps.THRESHOLD, sc["Ramp"] == max(sc.values())
    r3 = z["mv"] >= ps.RAMP_MV_Z or z["ramp"] >= ps.RAMP_Z
    highest = "" if r2 else f" (that is {top}, {sc[top]:+.2f})"
    lines = [
        f"**Ramp?** Score {sc['Ramp']:+.2f}, at least {ps.THRESHOLD}: {yes(r1)}. "
        f"Highest of the four scores: {yes(r2)}{highest}. "
        f"Mana value z {z['mv']:+.2f} (needs {ps.RAMP_MV_Z}) or ramp z {z['ramp']:+.2f} "
        f"(needs {ps.RAMP_Z}): {yes(r3)}.",
    ]
    result = "Ramp" if r1 and r2 and r3 else None
    if result is None:
        ok = z["combo"] >= ps.COMBO_Z
        lines.append(f"**Combo?** Combo pieces z {z['combo']:+.2f}, at least {ps.COMBO_Z}: "
                     f"{yes(ok)}.")
        result = "Combo" if ok else None
    if result is None:
        best = max(("Aggro", "Control"), key=sc.get)
        ok = sc[best] >= ps.THRESHOLD
        lines.append(f"**Aggro or Control?** Aggro {sc['Aggro']:+.2f}, Control "
                     f"{sc['Control']:+.2f}. The higher is {best}, at least {ps.THRESHOLD}: "
                     f"{yes(ok)}.")
        result = best if ok else "Midrange"
        if not ok:
            lines.append("Nothing passed, so it is **Midrange**.")
    assert result == style, "the rules in playstyle.classify changed: update explain()"
    return style, lines


def show_explanation(title: str, f: dict, scale=SCALE, extra: str = ""):
    style, lines = explain(f, scale)
    steps = "\\n".join(f"{i}. {x}" for i, x in enumerate(lines, start=1))
    display(Markdown(f"#### {title}: {style}\\n\\n{steps}\\n\\n{extra}"))


show_explanation(example["name"], ex_f)"""),
    # ------------------------------------------------------------------ 2
    md("""## 2. The eight measurements

| Measurement | How it is counted | Read it as |
|---|---|---|
| **Average mana value** | mean over spells, lands left out | how expensive the deck is |
| **Creatures** | copies whose front face is a creature | how much it wants to attack |
| **Cheap spells** | spells of mana value 0, 1 or 2 | how fast it starts |
| **Interaction** | removal + counterspell + discard tags, minus half the burn | how much it stops the opponent |
| **Card advantage** | the card advantage tag | how well it refills |
| **Ramp** | the ramp tag, with mana dorks counted at half | how much it speeds up its mana |
| **Burn** | the burn tag | damage it can aim |
| **Combo pieces** | nine enabler tags added up | how much it bends the rules |

Everything except mana value is scaled to 60 cards. Only the main deck counts.

Some choices worth knowing:

- **Burn counts half as interaction.** Lightning Bolt is tagged both removal and burn, but is
  often aimed at the player. It adds 0.5 to interaction and 1 to burn.
- **Mana dorks count half as ramp**, so a creature deck with Llanowar Elves doesn't become Ramp.
- **A card can count several times.** A removal spell that also makes you discard adds 2 to
  interaction. A creature that draws a card adds to both creatures and card advantage.
- **Lands count** for the tag measurements (a land can be ramp or removal), never for the curve.

The most important cards behind each measurement in this format. The numbers are what each card
adds to the average list: its average copies, times what one copy counts for."""),
    code("""FIELD = pd.Series(np.asarray(X60.mean(axis=0)).ravel(), index=card_ids)  # the average list


def top_cards(copies: pd.Series, feature: str, n: int = 8) -> list[str]:
    s = (copies * POINTS[feature]).nlargest(n)
    return [f"{feats.name(c)} ({v:.2f})" for c, v in s.items() if v > 0.005]


pd.DataFrame([{"measurement": NICE[f], "average list": round(float(FIELD @ POINTS[f]), 1),
               "top cards": ", ".join(top_cards(FIELD, f))}
              for f in LINEAR]).set_index("measurement")"""),
    # ------------------------------------------------------------------ 3
    md("""## 3. The mana curve

The curve feeds two measurements: the **average mana value** and the number of **cheap spells**.

| Score | Average mana value | Cheap spells |
|---|---|---|
| Aggro | lower is better (weight -1) | more is better (+1) |
| Control | higher helps a little (+0.5) | not used |
| Ramp | higher is better (+1) | fewer helps a little (-0.5) |
| Combo | not used | not used |

The average curve of each style's archetypes (each archetype counts once). The dark outline is
the average over all archetypes."""),
    code("""bucket = np.minimum(cmc.astype(int), len(CURVE_BUCKETS) - 1)
CURVE = pd.DataFrame({b: AVG.to_numpy()[:, (bucket == i) & (spell > 0)].sum(axis=1)
                      for i, b in enumerate(CURVE_BUCKETS)}, index=AVG.index)

fig = make_subplots(
    rows=1, cols=len(present), shared_yaxes=True, horizontal_spacing=0.02,
    subplot_titles=[f"{s} ({(STYLE == s).sum()})<br>average {F.loc[STYLE == s, 'mv'].mean():.2f}"
                    for s in present])
for i, s in enumerate(present, start=1):
    mean = CURVE[STYLE == s].mean()
    fig.add_bar(x=CURVE_BUCKETS, y=mean, marker_color=COLOR[s], showlegend=False, row=1, col=i,
                hovertemplate=f"{s}<br>mana value %{{x}}: %{{y:.1f}} cards<extra></extra>")
    fig.add_scatter(x=CURVE_BUCKETS, y=CURVE.mean(), mode="lines", row=1, col=i,
                    line=dict(color="#444444", width=1.5, shape="hvh"), name="all archetypes",
                    showlegend=i == 1, hoverinfo="skip")
fig.update_xaxes(type="category", title_text="mana value", title_font_size=11)
fig.update_yaxes(title_text="spells per 60 cards", col=1)
fig.update_layout(title=dict(text="Average mana curve by playstyle", y=0.97), height=430,
                  margin=dict(t=120, b=90), legend=dict(y=-0.2, yanchor="top"))
fig.show()

by_style = CURVE.groupby(STYLE).mean().reindex(present)
by_style.columns = [f"MV {b}" for b in by_style.columns]
by_style.insert(0, "average MV", F["mv"].groupby(STYLE).mean())
by_style.insert(1, "cheap spells", F["cheap"].groupby(STYLE).mean())
by_style.round(2)"""),
    md("""The two curve measurements against each other, one dot per archetype. Top left is cheap
with many early plays, bottom right is expensive. Styles overlap here: the curve alone doesn't
decide anything."""),
    code("""def style_scatter(fig, x, y, xname, yname, **kw):
    biggest = max(a.decks for a in archs.values())
    for s in present:
        ids = STYLE.index[STYLE == s]
        n = np.array([archs[a].decks for a in ids])
        fig.add_scatter(
            x=x[ids], y=y[ids], mode="markers", name=s, legendgroup=s,
            marker=dict(color=COLOR[s], symbol=SYMBOL[s], size=8 + 14 * np.sqrt(n / biggest),
                        line=dict(color="white", width=1)),
            customdata=np.stack([NAME[ids], n], axis=1),
            hovertemplate=f"%{{customdata[0]}}<br>{xname} %{{x:.2f}}, {yname} %{{y:.2f}}"
                          f"<br>%{{customdata[1]}} lists<extra>{s}</extra>", **kw)


def label_biggest(fig, x, y, n=5, **kw):
    for a in sorted(archs, key=lambda a: -archs[a].decks)[:n]:
        fig.add_annotation(x=x[a], y=y[a], text=short(NAME[a], 30), showarrow=False, yshift=17,
                           font=dict(size=10, color=MUTED), **kw)


fig = go.Figure()
style_scatter(fig, F["mv"], F["cheap"], "mana value", "cheap spells")
label_biggest(fig, F["mv"], F["cheap"])
fig.add_vline(x=SCALE["mv"][0], line_dash="dot", line_color=MUTED)
fig.add_hline(y=SCALE["cheap"][0], line_dash="dot", line_color=MUTED)
fig.update_layout(title="Curve of every archetype (dotted lines: format average, bigger = more lists)",
                  height=540, xaxis_title="average mana value",
                  yaxis_title="cheap spells per 60 cards")
fig.show()
r = np.corrcoef(F["mv"], F["cheap"])[0, 1]
print(f"Correlation {r:+.2f}. The closer to -1, the more the two measurements say the same thing, "
      "and the more Aggro counts the curve twice.")"""),
    md("""**A catch:** the mana value is the one printed on the card. Cards usually played for less
(delve, cascade and reanimation targets, alternative costs, double-sided cards) make a deck look
more expensive than it plays. The expensive cards this format plays most:"""),
    code("""rows = []
for c in card_ids:
    if cmc[col[c]] >= 5 and spell[col[c]]:
        share = X[:, col[c]].getnnz() / len(deck_ids)
        if share >= 0.01:
            rows.append({"card": feats.name(c), "mana value": f"{cmc[col[c]]:g}",
                         "in decks": f"{share:.1%}", "copies": FIELD[c],
                         "counts as": ", ".join(NICE[f] for f in LINEAR if POINTS.at[c, f])})
(pd.DataFrame(rows).sort_values("copies", ascending=False).head(15).drop(columns="copies")
   .set_index("card"))"""),
    # ------------------------------------------------------------------ 4
    md("""## 4. The tags

Interaction, card advantage, ramp, burn and combo pieces come from
[Scryfall Tagger](https://tagger.scryfall.com), where volunteers tag what each card does. Tags
form a hierarchy, and a card counts for every tag above its own. Lightning Bolt is tagged "burn
any" and "spot removal", so it counts as "burn" and "removal" too.

The tags the rules use, how many Magic cards carry each (with everything below it in the
hierarchy), and how many copies the average list in this format plays:"""),
    code("""USED = {
    "Interaction": list(ps.INTERACTION), "Card advantage": [ps.CARD_ADVANTAGE],
    "Ramp": [ps.RAMP, ps.MANA_DORK], "Burn": [ps.BURN], "Combo pieces": list(ps.COMBO),
}
TAG_COUNT, tag_label = {}, {}
rows, hidden = [], []
for group, ids in USED.items():
    for t in ids:
        tag = conn.execute("SELECT label, hidden FROM tags WHERE id = ?", (t,)).fetchone()
        tag_label[t] = tag["label"]
        (n,) = conn.execute(
            "SELECT COUNT(DISTINCT ct.oracle_id) FROM card_tags ct "
            "JOIN tag_closure tc ON tc.tag_id = ct.tag_id WHERE tc.ancestor_id = ?",
            (t,)).fetchone()
        TAG_COUNT[t] = np.array([t in feats.tags.get(c, ()) for c in card_ids], dtype=float)
        copies = FIELD * TAG_COUNT[t]
        best = [feats.name(c) for c, v in copies.nlargest(4).items() if v > 0]
        if tag["hidden"]:
            hidden.append(tag["label"])
        rows.append({"measurement": group, "tag": tag["label"], "Magic cards": n,
                     "copies in the average list": round(float(copies.sum()), 2),
                     "most played": ", ".join(best)})
if hidden:
    print("WARNING: hidden in your Tags tab, so they count as 0 everywhere:", hidden)
pd.DataFrame(rows).set_index(["measurement", "tag"])"""),
    md("""**Careful with hiding tags.** The measurements only see visible tags. Hiding one of the
tags above (or one below it in the hierarchy) in the app's Tags tab changes the measurements, and
so possibly the playstyles. The cell above prints a warning if one of the tags above is hidden.

How the tags split over the styles, in copies per 60 cards:"""),
    code("""group_of = {t: g for g, ids in USED.items() for t in ids}
PER_ARCH = pd.DataFrame({t: AVG.to_numpy() @ TAG_COUNT[t] for t in tag_label}, index=AVG.index)
grid = PER_ARCH.groupby(STYLE).mean().reindex(present)
shown = [t for t in tag_label if grid[t].max() >= 0.15]  # skip tags hardly anyone plays
grid = grid[shown]
fig = go.Figure(go.Heatmap(
    z=(grid / grid.max()).T, x=present, y=[f"{group_of[t]}: {tag_label[t]}" for t in shown],
    text=grid.T.round(1), texttemplate="%{text}", showscale=False,
    colorscale=[[0, "#f6f9fd"], [1, "#6ba6ea"]], zmin=0, zmax=1, xgap=2, ygap=2,
    hovertemplate="%{y}<br>%{x}: %{text} copies per 60<extra></extra>"))
fig.update_layout(title=dict(text="Tagged cards per 60, by style (darker = closer to the highest "
                                  "style in the row)", y=0.97),
                  height=140 + 34 * len(shown), margin=dict(l=260, t=110),
                  yaxis=dict(autorange="reversed"), xaxis=dict(side="top"))
fig.show()"""),
    md("""### What makes a deck Combo?

"Combo pieces" adds up nine tags, so it helps to see which one does the work. Below are the
archetypes with the most combo pieces, with their current style in brackets. Right of the dotted
line the Combo check passes.

Look for archetypes that get there on "reanimate" alone: that tag does a lot of the work, which
section 11 comes back to."""),
    code("""top = F["combo"].nlargest(14).index
limit = SCALE["combo"][0] + ps.COMBO_Z * SCALE["combo"][1]
by_size = sorted(ps.COMBO, key=lambda t: -PER_ARCH.loc[top, t].sum())
parts = [(tag_label[t], PER_ARCH.loc[top, t]) for t in by_size[:5]]
parts.append(("other combo tags", PER_ARCH.loc[top, by_size[5:]].sum(axis=1)))
labels = [f"{short(BASE[a], 34)} [{STYLE[a]}]" for a in top]
fig = go.Figure()
for (name, vals), c in zip(parts, ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", GREY]):
    if vals.max() >= 0.1:
        fig.add_bar(y=labels, x=vals, orientation="h", name=name, marker_color=c,
                    marker_line=dict(color="white", width=1),
                    hovertemplate=f"%{{y}}<br>{name}: %{{x:.1f}} per 60<extra></extra>")
fig.add_vline(x=limit, line_dash="dot", line_color=TEXT)
fig.update_layout(title=dict(text="Combo pieces per 60 cards, by tag", y=0.97), barmode="stack",
                  height=580, yaxis=dict(autorange="reversed"), margin=dict(l=310),
                  xaxis_title="combo pieces per 60 cards", legend=dict(traceorder="normal"))
fig.show()
pd.DataFrame([{"archetype": NAME[a], "style": STYLE[a], "combo pieces": round(F.at[a, "combo"], 1),
               "cards": ", ".join(top_cards(AVG.loc[a], "combo", 6))} for a in top]
             ).set_index("archetype")"""),
    # ------------------------------------------------------------------ 5
    md("""## 5. From numbers to z-scores

Is 20 creatures a lot? That depends on the format, so each measurement is compared with the
format's archetypes:

**z = (the deck's number - the average over archetypes) / the standard deviation over archetypes**

Each archetype counts once, however popular it is. Otherwise the most played deck would define
"typical", and every label could move when one deck gets popular. It also means playstyles are
**relative**: the same list can get another style in another format.

In the chart, the grey band is one standard deviation around the average, so dots outside it
stand out on that measurement."""),
    code("""fig = make_subplots(rows=4, cols=2, subplot_titles=ys, vertical_spacing=0.075,
                    horizontal_spacing=0.04, shared_yaxes=True)
rng = np.random.default_rng(0)
for k, f in enumerate(FEATURES):
    r_, c_ = k // 2 + 1, k % 2 + 1
    m, sd = SCALE[f]
    fig.add_vrect(x0=m - sd, x1=m + sd, fillcolor="#ededed", line_width=0, layer="below",
                  row=r_, col=c_)
    for i, s in enumerate(reversed(present)):
        ids = STYLE.index[STYLE == s]
        fig.add_scatter(
            x=F.loc[ids, f], y=i + rng.uniform(-0.22, 0.22, len(ids)), mode="markers",
            showlegend=False, row=r_, col=c_,
            marker=dict(color=COLOR[s], symbol=SYMBOL[s], size=9,
                        line=dict(color="white", width=0.5)),
            customdata=np.stack([NAME[ids], Z.loc[ids, f].round(2)], axis=1),
            hovertemplate="%{customdata[0]}<br>%{x:.1f} (z %{customdata[1]})"
                          f"<extra>{s}</extra>")
    fig.add_vline(x=m, line_color=MUTED, line_width=1, row=r_, col=c_)
fig.update_yaxes(tickvals=list(range(len(present))), ticktext=list(reversed(present)))
fig.update_layout(title=dict(text="Every archetype on every measurement (per 60 cards)", y=0.985),
                  height=1000, margin=dict(l=80, t=100))
fig.show()"""),
    md("""The same as one picture: a row per archetype, blue for above and orange for below the
format's average. The styles show up as colour patterns. Hover a cell for the real number."""),
    code("""win = pd.Series({a: SCORES.at[a, STYLE[a]] if STYLE[a] != "Midrange" else SCORES.loc[a].max()
                 for a in archs})
order = sorted(archs, key=lambda a: (ps.STYLES.index(STYLE[a]), -win[a]))
fig = go.Figure(go.Heatmap(
    z=Z.loc[order].clip(-3, 3), x=ys, y=[f"{STYLE[a]}: {short(BASE[a])}" for a in order],
    zmin=-3, zmax=3, colorscale=DIVERGING, text=Z.loc[order].round(1), texttemplate="%{text}",
    textfont_size=10, xgap=2, ygap=1, colorbar=dict(title="z-score", len=0.4),
    customdata=F.loc[order].round(1),
    hovertemplate="%{y}<br>%{x}: %{customdata} (z %{text})<extra></extra>"))
for i in range(1, len(order)):
    if STYLE[order[i]] != STYLE[order[i - 1]]:
        fig.add_hline(y=i - 0.5, line_color=TEXT, line_width=2)
fig.update_layout(title=dict(text="Z-scores of every archetype", y=0.99),
                  height=220 + 23 * len(order), margin=dict(l=350, t=170),
                  yaxis=dict(autorange="reversed"), xaxis=dict(side="top", tickangle=-30))
fig.show()"""),
    # ------------------------------------------------------------------ 6
    md("""## 6. From z-scores to scores

Four formulas turn the eight z-scores into four scores:

- **Aggro** = creatures + cheap spells - mana value + ½ burn - ½ card advantage
- **Control** = interaction + card advantage - creatures + ½ mana value
- **Ramp** = 1½ ramp + mana value - ½ cheap spells
- **Combo** = 2 combo pieces - ½ interaction

**Midrange has no score**: it is what's left when nothing stands out. The weights are our own
judgement of what players mean by these words, checked against well-known decks. They are not
learned from data, because no labelled data exists."""),
    code("""lim = float(WEIGHTS.abs().to_numpy().max())
fig = go.Figure(go.Heatmap(
    z=WEIGHTS, x=ys, y=list(WEIGHTS.index), zmin=-lim, zmax=lim,
    colorscale=DIVERGING, showscale=False, xgap=3, ygap=3, texttemplate="%{text}",
    text=[[f"{v:+g}" if v else "" for v in row] for row in WEIGHTS.to_numpy()],
    hovertemplate="%{y}: weight of %{x} = %{z:+g}<extra></extra>"))
fig.update_layout(title=dict(text="Weight of each measurement in each score", y=0.97), height=390,
                  yaxis=dict(autorange="reversed"), xaxis=dict(side="top", tickangle=-25),
                  margin=dict(l=80, t=180, b=20))
fig.show()"""),
    md("""The weight isn't the whole story: a measurement only matters if archetypes really differ
on it. This is how much of each style's own score comes from each measurement, averaged over the
archetypes of that style:"""),
    code("""share = pd.DataFrame({s: (Z[STYLE == s] * WEIGHTS.loc[s]).mean()
                      for s in WEIGHTS.index if (STYLE == s).any()}).T
fig = make_subplots(rows=1, cols=len(share), shared_yaxes=True, horizontal_spacing=0.03,
                    subplot_titles=[f"{s}<br>average score {share.loc[s].sum():.1f}"
                                    for s in share.index])
for i, s in enumerate(share.index, start=1):
    v = [share.at[s, f] if WEIGHTS.at[s, f] else None for f in FEATURES]
    fig.add_bar(y=ys, x=v, orientation="h", showlegend=False, row=1, col=i, marker_color=COLOR[s],
                text=["" if x is None else f"{x:+.1f}" for x in v], textposition="outside",
                hovertemplate="%{y}: %{x:+.2f}<extra></extra>")
    fig.add_vline(x=0, line_color=MUTED, line_width=1, row=1, col=i)
fig.update_xaxes(range=[min(-0.6, share.min().min() - 1), share.max().max() * 1.35])
fig.update_yaxes(autorange="reversed")
fig.update_layout(title=dict(text="Where each style's score comes from", y=0.97),
                  height=460, margin=dict(l=200, t=120))
fig.show()"""),
    # ------------------------------------------------------------------ 7
    md("""## 7. The decision

Three checks, in this order. The first one that passes wins:

1. **Ramp**, if all of these hold:
   - the Ramp score is at least **1.5**,
   - it is the highest of the four scores,
   - the mana value is clearly above average (z at least **0.3**), or there is a lot of ramp
     (z at least **1.5**).
2. **Combo**, if combo pieces are at least **1.0** standard deviation above average. This uses
   the z-score directly: the Combo *score* only matters in the Ramp check above.
3. **Aggro or Control**, whichever scores higher, if that score is at least **1.5**.
4. Otherwise **Midrange**.

The order matters. A deck full of combo pieces is Combo even if its Aggro score is higher, and
the extra Ramp condition keeps cheap creature decks with mana elves out of Ramp.

The checks as maps, starting with the last. The shaded areas are where check 3 gives Aggro
(right) or Control (top). A dot of another colour inside one was caught by an earlier check."""),
    code("""T = ps.THRESHOLD
x, y = SCORES["Aggro"], SCORES["Control"]
x0, x1 = x.min() - 0.8, x.max() + 0.8
y0, y1 = y.min() - 0.8, y.max() + 0.8
k = min(x1, y1)
fig = go.Figure()
fig.add_shape(type="path", fillcolor=COLOR["Aggro"], opacity=0.1, line_width=0, layer="below",
              path=f"M {T},{y0} L {x1},{y0} L {x1},{k} L {k},{k} L {T},{T} Z")
fig.add_shape(type="path", fillcolor=COLOR["Control"], opacity=0.1, line_width=0, layer="below",
              path=f"M {x0},{T} L {T},{T} L {k},{k} L {k},{y1} L {x0},{y1} Z")
style_scatter(fig, x, y, "Aggro", "Control")
for ax, ay, text, xa, ya in [(x1, y0, "Aggro", "right", "bottom"),
                             (x0, y1, "Control", "left", "top"),
                             (x0, y0, "Midrange", "left", "bottom")]:
    fig.add_annotation(x=ax, y=ay, text=text, showarrow=False, xanchor=xa, yanchor=ya,
                       font=dict(size=15, color=MUTED))
label_biggest(fig, x, y)
fig.update_layout(title="Check 3: Aggro or Control (bigger = more lists)", height=600,
                  xaxis=dict(title="Aggro score", range=[x0, x1]),
                  yaxis=dict(title="Control score", range=[y0, y1]))
fig.show()"""),
    md("""Checks 1 and 2. On the left, the shaded area is only the last of Ramp's three conditions:
dots inside it that aren't Ramp have too low a Ramp score, or a higher other score. On the right,
everything in the shaded area is Combo, unless the Ramp check caught it first."""),
    code("""fig = make_subplots(rows=1, cols=2, horizontal_spacing=0.1, subplot_titles=[
    "Check 1: Ramp's extra condition", "Check 2: Combo"])
zx, zy, zc = Z["ramp"], Z["mv"], Z["combo"]
far = 12
fig.add_shape(type="path", fillcolor=COLOR["Ramp"], opacity=0.13, line_width=0, layer="below",
              path=f"M {-far},{ps.RAMP_MV_Z} L {ps.RAMP_Z},{ps.RAMP_MV_Z} L {ps.RAMP_Z},{-far} "
                   f"L {far},{-far} L {far},{far} L {-far},{far} Z", row=1, col=1)
style_scatter(fig, zx, zy, "ramp z", "mana value z", row=1, col=1)
style_scatter(fig, zc, SCORES["Ramp"], "combo z", "Ramp score", row=1, col=2)
seen = set()
fig.for_each_trace(lambda t: t.update(showlegend=False) if t.name in seen else seen.add(t.name))
fig.add_vrect(x0=ps.COMBO_Z, x1=far, fillcolor=COLOR["Combo"], opacity=0.13, line_width=0,
              layer="below", row=1, col=2)
fig.update_xaxes(title="ramp (z)", range=[zx.min() - 0.5, zx.max() + 0.5], row=1, col=1)
fig.update_yaxes(title="mana value (z)", range=[zy.min() - 0.5, zy.max() + 0.5], row=1, col=1)
fig.update_xaxes(title="combo pieces (z)", range=[zc.min() - 0.5, zc.max() + 0.5], row=1, col=2)
fig.update_yaxes(title="Ramp score", row=1, col=2)
fig.update_layout(height=520, margin=dict(t=130), legend=dict(y=1.08),
                  title=dict(text="Checks 1 and 2", y=0.97))
fig.show()"""),
    # ------------------------------------------------------------------ 8
    md("""## 8. Every archetype and its deciding factor

- **why**: the measurements that add most to its style's score, with their z-scores. For
  Midrange: the score that came closest.
- **closest change**: the smallest change to a *single* measurement (in standard deviations) that
  would give it another style, written in cards per 60. A small one means the label is a close
  call.
- **lists**: how many decklists belong to the archetype."""),
    code("""def nearest_flip(f: dict, scale=SCALE):
    \"\"\"(z change, measurement, new style) of the smallest single change that flips the style.\"\"\"
    style = ps.classify(f, scale)[0]
    best = None
    for k in FEATURES:
        for sign in (1, -1):
            for step in np.arange(0.05, 4.01, 0.05):
                if best and step >= abs(best[0]):
                    break
                amount = f[k] + sign * step * scale[k][1]
                if amount < 0:
                    break  # can't have fewer than zero
                new = ps.classify({**f, k: amount}, scale)[0]
                if new != style:
                    best = (sign * step, k, new)
                    break
    return best


def why(a) -> str:
    s = STYLE[a]
    if s == "Midrange":
        near = SCORES.loc[a, ["Aggro", "Control", "Ramp"]].astype(float).idxmax()
        return f"nothing passes; closest is {near} ({SCORES.at[a, near]:+.1f})"
    if s == "Combo":
        return f"combo pieces {Z.at[a, 'combo']:+.1f}"
    part = (Z.loc[a] * WEIGHTS.loc[s]).astype(float).nlargest(3)
    return ", ".join(f"{NICE[f].lower()} {Z.at[a, f]:+.1f}" for f, v in part.items() if v > 0.2)


def flip_text(flip, scale=SCALE, cards: int = 60) -> str:
    if not flip:
        return "none within 4 standard deviations"
    dz, k, new = flip
    amount = dz * scale[k][1]
    if k == "mv":
        return f"average mana value {amount:+.2f}: {new}"
    return f"{NICE[k].lower()} {amount * cards / 60:+.1f} cards: {new}"


FLIP = {a: nearest_flip(F.loc[a].to_dict()) for a in archs}
pd.DataFrame([{
    "archetype": NAME[a], "style": STYLE[a], "lists": archs[a].decks,
    **SCORES.loc[a].round(1).to_dict(), "why": why(a), "closest change": flip_text(FLIP[a]),
} for a in order]).set_index("archetype")"""),
    md("""The five closest calls, each with the full reasoning:"""),
    code("""close = sorted((a for a in archs if FLIP[a]), key=lambda a: abs(FLIP[a][0]))[:5]
for a in close:
    show_explanation(BASE[a], F.loc[a].to_dict(),
                     extra=f"*Closest change:* {flip_text(FLIP[a])}")"""),
    md("""And the clearest example of each style, with the cards that decide it. Numbers are what each
card adds to the archetype's average 60-card list."""),
    code("""for s in present:
    ids = STYLE.index[STYLE == s]
    if s == "Midrange":  # the one furthest from every check
        a = max(ids, key=lambda a: abs(FLIP[a][0]) if FLIP[a] else 9)
        keys = []
    else:
        a = max(ids, key=lambda a: SCORES.at[a, s])
        parts = (Z.loc[a] * WEIGHTS.loc[s]).astype(float).nlargest(3)
        keys = ["combo"] if s == "Combo" else [
            f for f, v in parts.items() if f != "mv" and WEIGHTS.at[s, f] > 0 and v > 0]
    reason = why(a)
    text = [f"#### {s}: {BASE[a]}", f"{archs[a].decks:,} lists. {reason[0].upper()}{reason[1:]}.", ""]
    text += [f"- **{NICE[f]}**: {', '.join(top_cards(AVG.loc[a], f, 6))}" for f in keys]
    display(Markdown("\\n".join(text)))"""),
    # ------------------------------------------------------------------ 9
    md("""## 9. Which measurements matter most?

Test: pretend every archetype is exactly average on one measurement, run the same rules, and
count how many archetypes get another style. The more change, the more the decisions rest on that
measurement."""),
    code("""rows, moved = [], {}
for f in FEATURES:
    new = {a: ps.classify({**F.loc[a].to_dict(), f: SCALE[f][0]}, SCALE)[0] for a in archs}
    moved[f] = [(a, STYLE[a], new[a]) for a in archs if new[a] != STYLE[a]]
    rows.append({"f": f, "changed": len(moved[f]),
                 "lists": sum(archs[a].decks for a, *_ in moved[f])})
abl = pd.DataFrame(rows).sort_values("changed")
fig = go.Figure(go.Bar(
    y=[NICE[f] for f in abl["f"]], x=abl["changed"], orientation="h", marker_color=BLUE,
    text=abl["changed"], customdata=abl["lists"],
    hovertemplate="%{y}<br>%{x} archetypes change (%{customdata:,} lists)<extra></extra>"))
fig.update_layout(title=f"Archetypes (of {len(archs)}) that change style without each measurement",
                  xaxis_title="archetypes that change", height=420, margin=dict(l=200))
fig.show()
pd.DataFrame([{"without": NICE[f], "archetype": NAME[a], "was": was, "becomes": now}
              for f in abl["f"][::-1] for a, was, now in moved[f]]).set_index(
                  ["without", "archetype"])"""),
    md("""### How sensitive is it to the 1.5 threshold?

The threshold of 1.5 is a choice. Lower, and more archetypes become Aggro, Control or Ramp;
higher, and more fall back to Midrange. Combo has its own limit, so it only changes by picking up
archetypes that no longer pass the Ramp check."""),
    code("""steps = np.round(np.arange(0.5, 3.51, 0.1), 1)
saved, counts = ps.THRESHOLD, {}
try:
    for t in steps:
        ps.THRESHOLD = float(t)
        counts[t] = pd.Series([ps.classify(F.loc[a].to_dict(), SCALE)[0]
                               for a in archs]).value_counts()
finally:
    ps.THRESHOLD = saved
counts = pd.DataFrame(counts).reindex(ps.STYLES).fillna(0).T
fig = go.Figure()
for s in ps.STYLES:
    fig.add_scatter(x=counts.index, y=counts[s], mode="lines+markers", name=s,
                    line=dict(color=COLOR[s], width=2), marker=dict(symbol=SYMBOL[s], size=7),
                    hovertemplate=f"threshold %{{x}}: %{{y:.0f}} {s}<extra></extra>")
fig.add_vline(x=saved, line_dash="dot", line_color=TEXT, annotation_text="current",
              annotation_position="bottom right")
fig.update_layout(title="Archetypes per style for other thresholds", height=440,
                  xaxis_title="threshold", yaxis=dict(title="archetypes", rangemode="tozero"))
fig.show()"""),
    # ------------------------------------------------------------------ 10
    md("""## 10. Do single decks agree with their archetype?

An archetype's style comes from the average of its lists. Judging every list on its own is a
check: if an archetype's lists keep getting different styles, its label is shaky. Rows are the
archetype's style, columns the list's own."""),
    code("""inside = [d for d in deck_ids if d in member]
own = pd.Series([ps.classify(f, SCALE)[0] for f in D.loc[inside].to_dict("records")], index=inside)
home = pd.Series([STYLE[member[d]] for d in inside], index=inside)
n = pd.crosstab(home, own).reindex(index=present, columns=ps.STYLES, fill_value=0)
shares = n.div(n.sum(axis=1), axis=0)
fig = go.Figure(go.Heatmap(
    z=shares, x=list(ps.STYLES), y=present, colorscale=[[0, "#f6f9fd"], [1, "#6ba6ea"]],
    zmin=0, zmax=1, showscale=False, xgap=3, ygap=3, customdata=n,
    text=[[f"{v:.0%}" for v in row] for row in shares.to_numpy()], texttemplate="%{text}",
    hovertemplate="archetype %{y}, list %{x}: %{customdata:,} lists (%{text})<extra></extra>"))
fig.update_layout(title="Style of single lists, by their archetype's style", height=420,
                  yaxis=dict(autorange="reversed", title="archetype's style"),
                  xaxis=dict(title="list's own style"), margin=dict(l=100))
fig.show()
agree = own == home
print(f"{agree.mean():.1%} of {len(inside):,} lists get their archetype's style. "
      "The shakiest archetypes:")

arch_of = pd.Series([member[d] for d in inside], index=inside)
shaky = agree.groupby(arch_of).mean().nsmallest(10)
pd.DataFrame([{"archetype": NAME[a], "style": STYLE[a], "lists that agree": f"{v:.0%}",
               "most common other style": own[(arch_of == a) & ~agree].mode().iat[0]
               if v < 1 else ""} for a, v in shaky.items()]).set_index("archetype")"""),
    # ------------------------------------------------------------------ 11
    md("""## 11. Where the rules go wrong

Tags say what a card does, not why it is in the deck. Two weak spots, tested below by changing
the rule and seeing which archetypes move (the format's averages are worked out again too):

- **Cards that bring themselves back.** "Reanimate" is a combo tag, meant for decks that cheat a
  huge creature into play. But Scryfall also files cards that return *themselves* (Arclight
  Phoenix, Cauldron Familiar) under it, and those are often just hard to get rid of.
- **Lands that count as ramp.** For Tron's lands that's the point. For other lands it may not be."""),
    code("""REANIMATE_SELF = "7075fa3f-160d-4b83-b653-19c0292a6e77"  # tracked by id, like all tags


def restyle(points: pd.DataFrame, what: str) -> pd.DataFrame:
    \"\"\"Archetypes that would get another style if cards counted as in `points`.\"\"\"
    f2 = pd.DataFrame(AVG.to_numpy() @ points.to_numpy(), index=AVG.index, columns=LINEAR)
    f2["mv"] = F["mv"]
    sc2 = ps.scale(f2[FEATURES].to_dict("records"))
    st2 = {a: ps.classify(f2.loc[a].to_dict(), sc2)[0] for a in archs}
    return pd.DataFrame([{"what if": what, "archetype": NAME[a], "lists": archs[a].decks,
                          "now": STYLE[a], "would be": st2[a]}
                         for a in archs if st2[a] != STYLE[a]])


selfish = [c for c in card_ids if REANIMATE_SELF in feats.tags.get(c, ())
           and ps.COMBO[2] in feats.tags.get(c, ())]
p1 = POINTS.copy()
p1.loc[selfish, "combo"] -= 1
print("Self-returning cards that count as a combo piece, most played:",
      ", ".join(feats.name(c) for c in FIELD[selfish].nlargest(8).index))

lands = [c for c in card_ids if feats.is_land(c) and POINTS.at[c, "ramp"] > 0]
p2 = POINTS.copy()
p2.loc[lands, "ramp"] = 0.0
print("Lands that count as ramp, most played:",
      ", ".join(feats.name(c) for c in FIELD[lands].nlargest(8).index))

whatif = pd.concat([restyle(p1, "self-returning cards aren't combo pieces"),
                    restyle(p2, "lands aren't ramp")])
whatif.set_index(["what if", "archetype"]) if len(whatif) else "No archetype would change."
"""),
    md("""**Other known limits**

- **Combos without enabler tags are invisible.** Modern's Goblin Charbelcher, Neoform and
  Crashing Footfalls decks carry few of the nine combo tags, so most come out as Control or
  Midrange. Spotting them needs combo data (for example Commander Spellbook).
- **Near misses.** Modern's Amulet Titan has Ramp as its best score but neither an expensive
  curve nor quite enough ramp, so it ends up Midrange.
- **A gap between the checks.** A deck whose Combo score is its highest can't be Ramp, yet may
  miss the Combo check too. It then falls through to Midrange, like Pioneer's Simic Lier deck,
  even though about two thirds of its lists come out as Ramp on their own (section 10).
- **Labels are relative.** Comparing with the format means some decks will nearly always come out
  as Aggro or Control, even in a format where everything is fast.
- **Incomplete decks are scaled up** to 60 cards, so each card counts for more.
- **How the deck wins doesn't count**, and neither does the sideboard."""),
    # ------------------------------------------------------------------ 12
    md("""## 12. Tags the rules don't use

The rules use a handful of Scryfall's thousands of tags. Which others differ most between the
styles? For each style: the tags its archetypes play more of than the rest, in standard
deviations.

Read this as ideas, not proof. The labels come from the rules, so a tag that goes along with
creatures will of course look like Aggro. Tags with fewer than 2 copies per 60 in the style are
left out, and so are lands, the rules' own tags and everything below them."""),
    code("""rule_ids = list(tag_label)
marks = ",".join("?" * len(rule_ids))
below = {r[0] for r in conn.execute(
    f"SELECT tag_id FROM tag_closure WHERE ancestor_id IN ({marks})", rule_ids)} | set(rule_ids)
all_tags = sorted({t for c in card_ids for t in feats.tags.get(c, ())} - below)
tcol = {t: i for i, t in enumerate(all_tags)}
pairs = [(col[c], tcol[t]) for c in card_ids if not feats.is_land(c)
         for t in feats.tags.get(c, ()) if t in tcol]
M = sparse.csr_matrix((np.ones(len(pairs)), tuple(zip(*pairs))),
                      shape=(len(card_ids), len(all_tags)))
TAGS = pd.DataFrame((M.T @ AVG.to_numpy().T).T, index=AVG.index, columns=all_tags)
sd = TAGS.std()
fig = make_subplots(rows=len(present), cols=1, vertical_spacing=0.05, subplot_titles=present,
                    shared_xaxes=True)
for i, s in enumerate(present, start=1):
    here, there = TAGS[STYLE == s].mean(), TAGS[STYLE != s].mean()
    d = ((here - there) / sd)[(here >= 2) & (sd > 0)].nlargest(6)
    fig.add_bar(y=[feats.tag_labels[t] for t in d.index], x=d, orientation="h", row=i, col=1,
                marker_color=COLOR[s], showlegend=False,
                customdata=np.stack([here[d.index], there[d.index]], axis=1),
                hovertemplate="%{y}<br>%{customdata[0]:.1f} per 60 here, %{customdata[1]:.1f} "
                              "in the other styles<extra></extra>")
    fig.update_yaxes(autorange="reversed", row=i, col=1)
fig.update_xaxes(title_text="standard deviations above the other styles", row=len(present), col=1)
fig.update_layout(title=dict(text="Tags that set each style apart", y=0.99),
                  height=190 * len(present) + 120, margin=dict(l=230, t=90))
fig.show()"""),
    # ------------------------------------------------------------------ 13
    md("""## 13. Your own decks

Every deck in your library, judged against its own format (or `FORMAT` if it has none, or if we
have no archetypes for its format). "Closest change" is the single change that would turn it into
another style."""),
    code("""scales = {FORMAT: SCALE}
rows, details = [], []
for d in my_decks.values():
    if not d["cards"]:
        continue
    fmt = d["format"] or FORMAT
    if fmt not in scales:
        m = ArchetypeModel.load(conn, fmt)
        scales[fmt] = m.style_scale if m and m.style_scale else None
    if not scales[fmt]:
        fmt = FORMAT
    sc = scales[fmt]
    f = ps.features(d["cards"], feats)
    style, scores = ps.classify(f, sc)
    n_cards = sum(d["cards"].values())
    change = flip_text(nearest_flip(f, sc), sc, n_cards)
    rows.append({"deck": d["name"], "against": fmt, "cards": n_cards, "style": style, **scores,
                 "closest change": change})
    details.append((f"{d['name']} ({fmt})", f, sc))
display(pd.DataFrame(rows).set_index("deck"))
for title, f, sc in details:
    show_explanation(title, f, sc)"""),
    md("""**To change the rules**, edit `backend/src/rhysticdb/analysis/playstyle.py` (the tags at the
top, the weights and thresholds in `classify`), then run from `backend/`:

```
uv run python -m rhysticdb.meta archetypes --format pioneer --relabel
```

That recomputes playstyles and archetype names in seconds. This notebook checks itself against
those rules: if the formulas change, a cell stops with a message saying what to update."""),
]

nb = nbf.v4.new_notebook(cells=cells)
for i, cell in enumerate(nb.cells):
    cell["id"] = f"cell-{i:02d}"  # stable ids keep git diffs small
nb.metadata["kernelspec"] = {"name": "python3", "display_name": "Python 3", "language": "python"}
out = Path(__file__).with_name("playstyles.ipynb")
nbf.write(nb, out)
print(f"wrote {out}")
