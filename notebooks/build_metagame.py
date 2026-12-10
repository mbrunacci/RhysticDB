"""Writes notebooks/metagame.ipynb (without outputs).

The notebook is generated from this script so its code stays reviewable in plain Python.
Edit the cells here, then run from backend/:

    uv run python ../notebooks/build_metagame.py
"""

from pathlib import Path

import nbformat as nbf

md = nbf.v4.new_markdown_cell
code = nbf.v4.new_code_cell

cells = [
    md("""# RhysticDB metagame analysis

A visual tour of the tournament data and what the recommender does with it:

1. What data we have
2. Card play rates over time (the metagame shifting)
3. The most played cards
4. Synergy network: which cards are played together
5. Archetypes: the metagame over time
6. The hide-cards test: how good are the suggestions?
7. Suggestions for one of your decks

**Run it** from `backend/` with `uv run jupyter lab ../notebooks/metagame.ipynb`.
To use another Jupyter (VS Code, a global install), register the project environment as a
kernel once, from `backend/`:
```
uv run python -m ipykernel install --user --name rhysticdb --display-name RhysticDB
```
and pick "RhysticDB" as the kernel. The data comes from the local
database, so import tournaments first (see `docs/METAGAME.md`).

**Data sources.** Most lists come from the MTGODecklistCache archive (local analysis only,
never republish these numbers or charts) and stop in June 2025. Recent events come from
TopDeck.gg. Data provided by [TopDeck.gg](https://topdeck.gg).

Charts are interactive: hover for details, click legend entries to hide series."""),
    code("""from __future__ import annotations

import math

import networkx as nx
import pandas as pd
import plotly.graph_objects as go
import plotly.io as pio

from rhysticdb import db
from rhysticdb.analysis.archetypes import ArchetypeModel
from rhysticdb.analysis.cooccurrence import CoOccurrence
from rhysticdb.analysis.evaluate import hide_cards_test
from rhysticdb.analysis.features import CardFeatures
from rhysticdb.analysis.model import FormatModel
from rhysticdb.analysis.winrates import WinRates, load_matches
from rhysticdb.config import settings
from rhysticdb.meta.importer import load_decks
from rhysticdb.meta.schema import init_meta

FORMAT = "modern"      # any imported format: modern, pioneer...
EXAMPLE_DECK_ID = 1    # a deck from the app's library (the id in the URL, #/c/1)
MIN_LISTS_PER_MONTH = 200  # months with fewer lists are too noisy for trends

conn = db.connect(settings.db_path)
init_meta(conn)

# Chart look: fixed colour order (colour-blind checked), light grid, white background.
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
OTHER = "#b4b4b4"
TEXT, MUTED = "#191919", "#666666"
pio.templates["rhystic"] = go.layout.Template(
    layout=dict(
        font=dict(family="system-ui, Segoe UI, sans-serif", size=13, color=TEXT),
        colorway=SERIES,
        xaxis=dict(gridcolor="#ececec", linecolor="#c8c8c8", zeroline=False),
        yaxis=dict(gridcolor="#ececec", linecolor="#c8c8c8", zeroline=False),
        hoverlabel=dict(bgcolor="white", font_size=12),
        legend=dict(orientation="h", y=1.02, yanchor="bottom", x=0, title_text=""),
        margin=dict(l=60, r=30, t=90, b=50),
        bargap=0.15,
    )
)
pio.templates.default = "plotly_white+rhystic"

def card_names(ids) -> dict[str, str]:
    ids = list(set(ids))
    out = {}
    for i in range(0, len(ids), 500):
        chunk = ids[i : i + 500]
        q = f"SELECT oracle_id, name FROM cards WHERE oracle_id IN ({','.join('?' * len(chunk))})"
        out.update({r["oracle_id"]: r["name"] for r in conn.execute(q, chunk)})
    return out

basics = {r["oracle_id"] for r in conn.execute(
    "SELECT oracle_id FROM cards WHERE type_line LIKE 'Basic%Land%'")}"""),
    md("""## 1. What data we have

Decklists per month and source. The gap between mid 2025 and autumn 2026 is real: the archive
stopped, and TopDeck only has a few 60-card lists (most players there don't share theirs)."""),
    code("""overview = pd.read_sql_query(
    \"\"\"SELECT substr(e.start_date, 1, 7) AS month, e.source,
              COUNT(DISTINCT e.id) AS events, COUNT(d.id) AS entries, SUM(d.has_list) AS lists
       FROM meta_events e JOIN meta_decks d ON d.event_id = e.id
       WHERE e.format = ? GROUP BY 1, 2 ORDER BY 1\"\"\",
    conn, params=(FORMAT,),
)
overview["month"] = pd.to_datetime(overview["month"])
source_names = {"mtgodecklistcache": "MTGODecklistCache archive", "topdeck": "TopDeck.gg"}

fig = go.Figure()
for i, (source, rows) in enumerate(overview.groupby("source")):
    fig.add_bar(
        x=rows["month"], y=rows["lists"], name=source_names.get(source, source),
        marker_color=SERIES[i], customdata=rows[["events", "entries"]],
        hovertemplate="%{x|%b %Y}<br>%{y:,} lists from %{customdata[1]:,} entries"
                      " in %{customdata[0]} events<extra></extra>",
    )
recent = overview[overview["source"] == "topdeck"]
if len(recent):  # TopDeck bars are too small to see next to the archive
    fig.add_annotation(
        x=recent["month"].iloc[len(recent) // 2], y=0, yanchor="bottom", yshift=8,
        text=f"TopDeck: {recent['lists'].sum()} lists<br>from {recent['entries'].sum()} entries",
        showarrow=False, font=dict(size=12, color=MUTED),
    )
fig.update_layout(title=f"{FORMAT.title()} decklists per month", barmode="stack",
                  yaxis_title="decklists", height=380)
fig.show()

totals = overview.groupby("source")[["events", "entries", "lists"]].sum()
totals.index = totals.index.map(lambda s: source_names.get(s, s))
totals"""),
    md("""## 2. Card play rates over time

Without archetype labels (that's the next step of the plan) the clearest view of the metagame
is how often each card shows up. Below: the share of main decks playing a card, per month,
for the cards that gained and lost the most between the first and last three months.
Sharp drops often line up with ban announcements; rises often follow new sets."""),
    code("""monthly = pd.read_sql_query(
    \"\"\"SELECT substr(e.start_date, 1, 7) AS month, c.oracle_id, COUNT(DISTINCT d.id) AS decks
       FROM meta_events e
       JOIN meta_decks d ON d.event_id = e.id AND d.has_list = 1
       JOIN meta_deck_cards c ON c.deck_id = d.id AND c.board = 'main'
       WHERE e.format = ? GROUP BY 1, 2\"\"\",
    conn, params=(FORMAT,),
)
lists_per_month = pd.read_sql_query(
    \"\"\"SELECT substr(e.start_date, 1, 7) AS month, COUNT(*) AS lists
       FROM meta_events e JOIN meta_decks d ON d.event_id = e.id AND d.has_list = 1
       WHERE e.format = ? GROUP BY 1\"\"\",
    conn, params=(FORMAT,),
).set_index("month")["lists"]
good_months = lists_per_month[lists_per_month >= MIN_LISTS_PER_MONTH].index

share = (
    monthly[monthly["month"].isin(good_months) & ~monthly["oracle_id"].isin(basics)]
    .pivot(index="month", columns="oracle_id", values="decks")
    .fillna(0)
    .div(lists_per_month[good_months], axis=0)
    .sort_index()
)
share.index = pd.to_datetime(share.index)
share = share.loc[:, share.max() >= 0.05]  # cards that reach 5% of decks at some point
change = share.tail(3).mean() - share.head(3).mean()
names = card_names(share.columns)
print(f"{len(share)} months with at least {MIN_LISTS_PER_MONTH} lists: "
      f"{share.index[0]:%b %Y} to {share.index[-1]:%b %Y}")

def spread_labels(values: dict, gap: float) -> dict:
    \"\"\"Label heights next to line ends, nudged apart so they don't overlap.\"\"\"
    out, last = {}, None
    for key, v in sorted(values.items(), key=lambda kv: kv[1]):
        y = v if last is None else max(v, last + gap)
        out[key] = last = y
    return out

def trend_chart(card_ids, title):
    fig = go.Figure()
    ends = {oid: share[oid].iloc[-1] for oid in card_ids}
    label_y = spread_labels(ends, gap=share[list(card_ids)].values.max() * 0.06)
    for i, oid in enumerate(card_ids):
        fig.add_scatter(
            x=share.index, y=share[oid], name=names.get(oid, oid), mode="lines+markers",
            line=dict(width=2, color=SERIES[i]), marker=dict(size=8),
            hovertemplate=f"{names.get(oid, oid)}<br>%{{x|%b %Y}}: %{{y:.0%}} of decks"
                          "<extra></extra>",
        )
        fig.add_annotation(  # direct label at the end of each line
            x=share.index[-1], y=label_y[oid], text=names.get(oid, oid),
            xanchor="left", xshift=10, showarrow=False, font=dict(size=12, color=TEXT),
        )
    fig.update_layout(title=title, yaxis_tickformat=".0%", yaxis_title="share of decks",
                      hovermode="x unified", height=420, margin=dict(r=190))
    fig.show()

trend_chart(change.nlargest(4).index, "Cards on the rise")
trend_chart(change.nsmallest(4).index, "Cards on the way out")"""),
    md("""## 3. The most played cards

Share of all decklists that play each card (basic lands left out), with the average number
of copies when it is played. Staples at the top are in almost every archetype."""),
    code("""decks = load_decks(conn, FORMAT)
feats = CardFeatures(conn, {c for d in decks.values() for c in d})
print(f"{len(decks):,} {FORMAT} decklists, {len(feats.info):,} different cards")

plays = pd.DataFrame(
    [(oid, qty) for d in decks.values() for oid, qty in d.items()], columns=["oracle_id", "qty"]
)
popular = (
    plays[~plays["oracle_id"].isin(basics)]
    .groupby("oracle_id")["qty"].agg(decks="size", copies="mean")
    .assign(share=lambda t: t["decks"] / len(decks))
    .nlargest(25, "decks")
)
popular["name"] = popular.index.map(feats.name)
popular["land"] = popular.index.map(feats.is_land)

fig = go.Figure()
for land, color, label in ((False, SERIES[0], "spells"), (True, SERIES[1], "lands")):
    rows = popular[popular["land"] == land]
    fig.add_bar(
        y=rows["name"], x=rows["share"], orientation="h", name=label, marker_color=color,
        customdata=rows[["decks", "copies"]],
        hovertemplate="%{y}<br>in %{x:.0%} of decks (%{customdata[0]:,})"
                      "<br>%{customdata[1]:.1f} copies on average<extra></extra>",
    )
fig.update_layout(
    title=f"Most played {FORMAT} cards", xaxis_tickformat=".0%", xaxis_title="share of decks",
    yaxis=dict(categoryorder="array", categoryarray=popular["name"][::-1]),
    height=640, margin=dict(l=220),
)
fig.show()"""),
    md("""## 4. Synergy network

Each dot is one of the most played non-land cards; a line joins two cards that are played
together much more often than chance (NPMI at least `MIN_NPMI`, on a -1 to 1 scale). Colours
are groups found automatically (Louvain communities): they are a first look at archetypes,
named after their most played card. Dot size follows popularity."""),
    code("""TOP_CARDS = 90
MIN_NPMI = 0.35

cooc = CoOccurrence(d.keys() for d in decks.values())
nodes = [c for c, _ in cooc.count.most_common() if not feats.is_land(c)][:TOP_CARDS]
G = nx.Graph()
G.add_nodes_from(nodes)
for i, a in enumerate(nodes):
    for b in nodes[i + 1 :]:
        v = cooc.npmi(a, b)
        if v is not None and v >= MIN_NPMI:
            G.add_edge(a, b, weight=v)
G.remove_nodes_from([n for n in list(G) if G.degree(n) == 0])

groups = sorted(nx.community.louvain_communities(G, weight="weight", seed=1), key=len,
                reverse=True)
group_of = {n: gi for gi, g in enumerate(groups) for n in g}

# Lay out each connected piece on its own (otherwise separate pieces drift far apart):
# the biggest in the middle, the others in a column to its right, sized by card count.
pos = {}
pieces = sorted(nx.connected_components(G), key=len, reverse=True)
column_y = 1.0
for pi, piece in enumerate(pieces):
    scale = math.sqrt(len(piece) / len(pieces[0]))
    sub = nx.kamada_kawai_layout(G.subgraph(piece)) if len(piece) > 2 else {
        n: (0.5 * j, 0.0) for j, n in enumerate(piece)}
    if pi == 0:
        cx, cy = 0.0, 0.0
    else:
        cx, cy = 1.6, column_y - scale
        column_y -= 2 * scale + 0.2
    pos.update({n: (cx + scale * x, cy + scale * y) for n, (x, y) in sub.items()})

edge_x, edge_y = [], []
for a, b in G.edges:
    edge_x += [pos[a][0], pos[b][0], None]
    edge_y += [pos[a][1], pos[b][1], None]
fig = go.Figure(go.Scatter(x=edge_x, y=edge_y, mode="lines", hoverinfo="skip",
                           line=dict(width=0.6, color="#d6d6d6"), showlegend=False))
for gi, g in enumerate(groups):
    members = sorted(g, key=lambda n: -cooc.count[n])
    other = gi >= len(SERIES) - 1  # keep the colour count small; small groups share grey
    label = "smaller groups" if other else f"around {feats.name(members[0])}"
    fig.add_scatter(
        x=[pos[n][0] for n in members], y=[pos[n][1] for n in members],
        mode="markers+text", name=label, legendgroup=label, showlegend=gi <= len(SERIES) - 1,
        marker=dict(size=[8 + 22 * math.sqrt(cooc.count[n] / cooc.n) for n in members],
                    color=OTHER if other else SERIES[gi], line=dict(width=2, color="white")),
        text=[feats.name(n) if r == 0 and not other else "" for r, n in enumerate(members)],
        textposition="top center", textfont=dict(size=11, color=TEXT),
        customdata=[[feats.name(n), cooc.count[n] / cooc.n, G.degree(n)] for n in members],
        hovertemplate="%{customdata[0]}<br>in %{customdata[1]:.0%} of decks"
                      "<br>%{customdata[2]} strong partners<extra></extra>",
    )
fig.update_layout(title=f"{FORMAT.title()} synergy network ({len(G)} cards, {len(G.edges)} links)",
                  xaxis=dict(visible=False), yaxis=dict(visible=False, scaleanchor="x"),
                  legend=dict(orientation="v", x=1.01, y=1, yanchor="top"),
                  height=720, margin=dict(r=260), hovermode="closest")
fig.show()

pd.DataFrame(
    [{"group": f"around {feats.name(max(g, key=cooc.count.get))}", "cards": len(g),
      "members": ", ".join(feats.name(n) for n in sorted(g, key=lambda n: -cooc.count[n])[:8])}
     for g in groups]
)"""),
    md("""## 5. Archetypes: the metagame over time

Archetypes are groups of decks that play mostly the same cards, found by clustering the
decklists (see `analysis/archetypes.py`). Build them first, from `backend/`:
`uv run python -m rhysticdb.meta archetypes --format modern`. Names are the archetype's colours
and its two most typical spells, so they won't match community names exactly. Below: the share
of decklists in the biggest archetypes per month (months with few lists left out), then the
full list."""),
    code("""TOP_ARCHETYPES = 7  # the rest are grouped as "everything else"

archetype_model = ArchetypeModel.load(conn, FORMAT)
if archetype_model is None:
    print(f"No archetypes yet: run `uv run python -m rhysticdb.meta archetypes --format {FORMAT}`")
else:
    monthly_arch = pd.read_sql_query(
        \"\"\"SELECT substr(e.start_date, 1, 7) AS month, da.archetype_id, COUNT(*) AS decks
           FROM meta_events e
           JOIN meta_decks d ON d.event_id = e.id AND d.has_list = 1
           LEFT JOIN meta_deck_archetypes da ON da.deck_id = d.id
           WHERE e.format = ? GROUP BY 1, 2\"\"\",
        conn, params=(FORMAT,),
    )
    monthly_arch = monthly_arch[monthly_arch["month"].isin(good_months)]
    biggest = [a.id for a in archetype_model.archetypes[:TOP_ARCHETYPES]]
    labels = {a.id: a.label for a in archetype_model.archetypes}
    monthly_arch["group"] = monthly_arch["archetype_id"].map(
        lambda a: labels[a] if a in biggest else "everything else")
    arch_share = (
        monthly_arch.pivot_table(index="month", columns="group", values="decks", aggfunc="sum")
        .fillna(0)
    )
    arch_share = arch_share.div(arch_share.sum(axis=1), axis=0)
    arch_share.index = pd.to_datetime(arch_share.index)

    fig = go.Figure()
    for i, group in enumerate([labels[a] for a in biggest] + ["everything else"]):
        color = OTHER if group == "everything else" else SERIES[i]
        fig.add_scatter(
            x=arch_share.index, y=arch_share[group], name=group, stackgroup="one",
            mode="lines", line=dict(width=0.5, color="white"), fillcolor=color,
            hovertemplate=f"{group}<br>%{{x|%b %Y}}: %{{y:.0%}}<extra></extra>",
        )
    fig.update_layout(title=f"{FORMAT.title()} metagame by archetype", yaxis_tickformat=".0%",
                      yaxis=dict(range=[0, 1], title="share of decklists"), hovermode="x unified",
                      legend=dict(orientation="v", x=1.01, y=1, yanchor="top"),
                      height=480, margin=dict(r=330))
    fig.show()

    clustered = sum(a.decks for a in archetype_model.archetypes)
    print(f"{len(archetype_model.archetypes)} archetypes, built {archetype_model.built_at}; "
          f"{1 - clustered / len(decks):.1%} of decklists fit none of them")
    pd.DataFrame(
        [{"archetype": a.label, "decks": a.decks, "share": f"{a.share:.1%}",
          "typical cards": ", ".join(f"{feats.name(s['oracle_id'])} ({s['share']:.0%})"
                                     for s in a.signature[:6])}
         for a in archetype_model.archetypes]
    )"""),
    md("""## 6. Win rates

Which archetypes won, from Swiss rounds only (top-cut matches flatter the decks that got
there), with draws as half a win and mirror matches left out. The dots are the raw win rate
with its 95% interval; the diamonds are the Bradley-Terry estimate, which also accounts for who
each archetype happened to face and pulls small samples towards 50%. The archive stops in
June 2025, so bans since then are not reflected. Then the matchup table of the most played
archetypes: each raw result pulled towards what Bradley-Terry predicts for the pair."""),
    code("""MIN_GAMES = 200      # archetypes with fewer Swiss games are left out of the chart
MATCHUP_ARCHETYPES = 10

if archetype_model is not None:
    wr = WinRates.build(load_matches(conn, FORMAT))
    rows = pd.DataFrame(
        [{"id": a, "archetype": labels.get(a, str(a)), **wr.archetype(a)} for a in wr.records]
    )
    rows = rows[rows["games"] >= MIN_GAMES].sort_values("expected")
    lo = rows["interval"].map(lambda iv: iv[0])
    hi = rows["interval"].map(lambda iv: iv[1])
    fig = go.Figure()
    fig.add_scatter(
        x=rows["win_rate"], y=rows["archetype"], mode="markers", name="raw win rate",
        marker=dict(size=9, color=SERIES[0]),
        error_x=dict(type="data", symmetric=False, array=hi - rows["win_rate"],
                     arrayminus=rows["win_rate"] - lo, color=SERIES[0], thickness=1.5),
        customdata=rows[["games", "field_share"]],
        hovertemplate="%{y}<br>%{x:.1%} over %{customdata[0]:,} games, "
                      "%{customdata[1]:.1%} of the field<extra></extra>",
    )
    fig.add_scatter(
        x=rows["expected"], y=rows["archetype"], mode="markers", name="Bradley-Terry estimate",
        marker=dict(size=9, symbol="diamond", color=SERIES[1]),
        hovertemplate="%{y}<br>Bradley-Terry: %{x:.1%}<extra></extra>",
    )
    fig.add_vline(x=0.5, line=dict(color=OTHER, dash="dot"))
    fig.update_layout(
        title=f"{FORMAT.title()} archetype win rates ({len(wr.matches):,} Swiss matches)",
        xaxis=dict(tickformat=".0%", title="win rate"), height=26 * len(rows) + 160,
        margin=dict(l=420), legend=dict(orientation="h", y=1.02, yanchor="bottom", x=0),
    )
    fig.show()"""),
    code("""if archetype_model is not None:
    common = sorted(wr.field, key=lambda a: -wr.field[a])[:MATCHUP_ARCHETYPES]
    names = [labels.get(a, str(a)) for a in common]
    grid = [[wr.matchup(a, b) for b in common] for a in common]
    z = [[m["win_rate"] if m else None for m in row] for row in grid]
    text = [[f"{m['win_rate']:.0%}<br>{m['games']}" if m else "" for m in row] for row in grid]
    fig = go.Figure(go.Heatmap(
        z=z, x=names, y=names, text=text, texttemplate="%{text}", zmid=0.5, zmin=0.3, zmax=0.7,
        colorscale=[[0, SERIES[7]], [0.5, "#f2f2f2"], [1, SERIES[0]]],
        colorbar=dict(title="row wins", tickformat=".0%"),
        hovertemplate="%{y}<br>vs %{x}: %{z:.1%}<extra></extra>",
    ))
    fig.update_layout(
        title="Matchups: the row archetype's win rate against the column (games below)",
        yaxis=dict(autorange="reversed"), xaxis=dict(tickangle=35), height=720,
        margin=dict(l=380, b=260),
    )
    fig.show()"""),
    md("""## 7. The hide-cards test

How we judge the recommender: take real decks the model has not seen, hide 3 non-land cards,
and check whether the suggestions find them. *recall@10* is the share of hidden cards found
in the top 10, *MRR* rewards finding one near the top (1.0 = always first). "Most popular
cards" is the baseline any method must beat. This cell takes a minute or so."""),
    code("""result = hide_cards_test(decks, feats.is_land, hide=3, max_test=2000)
metrics = ["recall@10", "recall@25", "mrr"]
labels = {"cooccurrence": "co-occurrence (ours)", "popularity": "most popular cards"}

fig = go.Figure()
for i, method in enumerate(["cooccurrence", "popularity"]):
    values = [result[method][m] for m in metrics]
    fig.add_bar(x=["found in top 10", "found in top 25", "MRR"], y=values, name=labels[method],
                marker_color=SERIES[i], text=[f"{v:.2f}" for v in values], textposition="outside",
                hovertemplate=f"{labels[method]}<br>%{{x}}: %{{y:.3f}}<extra></extra>")
fig.update_layout(
    title=f"Hide-cards test on {FORMAT}: {result['test_decks']:,} test decks, "
          f"trained on {result['train_decks']:,}",
    barmode="group", yaxis=dict(range=[0, 1.08], title="score (higher is better)"), height=400,
)
fig.show()
pd.DataFrame({labels[m]: result[m] for m in ("cooccurrence", "popularity")}).T"""),
    md("""## 8. Suggestions for one of your decks

The same analysis as the Suggestions tab in the app, for the deck `EXAMPLE_DECK_ID`, in its
own format (or `FORMAT` if it has none). `THEME` is the app's slider: 0 ranks cards by
competitive fit only (what tournament decks play with yours), 1 by your deck's theme only
(rules text, creature types, tags), 0.5 balances the two."""),
    code("""deck_row = conn.execute(
    "SELECT * FROM collections WHERE id = ?", (EXAMPLE_DECK_ID,)
).fetchone()
deck_format = (deck_row["format"] if deck_row else None) or FORMAT
mine = {r["oracle_id"]: r["quantity"] for r in conn.execute(
    "SELECT oracle_id, SUM(quantity) AS quantity FROM collection_cards "
    "WHERE collection_id = ? AND board = 'main' GROUP BY oracle_id", (EXAMPLE_DECK_ID,))}
model = FormatModel.build(conn, deck_format)
THEME = 0.5
analysis = model.analyse(conn, mine, top=15, theme=THEME)
syn = analysis["synergy"]
print(f"{deck_row['name'] if deck_row else 'deck'} ({deck_format}), {sum(mine.values())} cards, "
      f"compared with {analysis['decks']:,} decklists")
if syn["synergy"] is not None:
    print(f"Synergy: {syn['synergy']:.2f} (average NPMI, -1..1), data for "
          f"{syn['coverage']:.0%} of card pairs")
if analysis["unplayed"]:
    print("Not in any tournament deck:", ", ".join(c["name"] for c in analysis["unplayed"]))
if analysis["theme"]:
    print("Theme:", ", ".join(analysis["theme"]["features"]))
    print("Core cards:", ", ".join(c["name"] for c in analysis["theme"]["core"]))
for a in analysis["archetypes"]:
    played = sum(c["in_deck"] for c in a["cards"])
    print(f"Archetype {a['label']}: {a['similarity']:.0%} similar "
          f"({'fits' if a['fits'] else 'loose'}), "
          f"plays {played} of its {len(a['cards'])} typical cards")

sugg = pd.DataFrame(analysis["suggestions"])
sugg["why"] = sugg["because"].map(", ".join)
sugg["shares"] = sugg["shares"].map(", ".join)
fig = go.Figure(go.Bar(
    y=sugg["name"], x=sugg["score"], orientation="h", marker_color=SERIES[0],
    customdata=sugg[["competitive", "on_theme", "why", "shares"]],
    hovertemplate="%{y}<br>competitive top %{customdata[0]}%, theme top %{customdata[1]}%"
                  "<br>with %{customdata[2]}<br>shares %{customdata[3]}<extra></extra>",
))
fig.update_layout(title=f"Suggested cards ({THEME:.0%} theme; score = blended log-rank)",
                  yaxis=dict(autorange="reversed"), xaxis_title="score", height=520,
                  margin=dict(l=220))
fig.show()
sugg[["name", "competitive", "on_theme", "fit", "decks", "why", "shares"]]"""),
    code("""comparison = pd.DataFrame(analysis["comparison"]["rows"])
print(f"Per {analysis['comparison']['per']} cards, against the "
      f"{len(analysis['comparison']['neighbours'])} most similar lists "
      "(low/high = the middle half of those lists)")
comparison[["label", "you", "typical", "low", "high", "outside"]]"""),
]

nb = nbf.v4.new_notebook(cells=cells)
nb.metadata["kernelspec"] = {"name": "python3", "display_name": "Python 3", "language": "python"}
out = Path(__file__).with_name("metagame.ipynb")
nbf.write(nb, out)
print(f"wrote {out}")
