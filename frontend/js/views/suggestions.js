// Suggestions tab, top to bottom:
//   1. Deck analysis: synergy, the closest archetype and how that archetype does in tournaments.
//   2. Top suggestions: the biggest differences from the most similar tournament lists, each
//      with the cards that act on it (your cards to cut, or cards to add).
//   3. More cards that fit: cards ranked by competitive fit and the deck's theme, balanced by
//      the slider at the top (0 = competitive only, 1 = theme only).
// Data: imported tournaments. Results are kept per deck and recalculated when the main deck or
// the format changes, except right after an edit made here: then the old result stays (with
// current copy counts) until the user presses "Recalculate suggestions" or switches tabs.
import { api } from "../api.js";
import { formatName } from "../state.js";
import { creditHtml, esc, icon, manaCost, openCardModal, pct, toast } from "../ui.js";

const chosenFormat = {}; // collection id -> format picked here when the deck has none
const cache = {}; // collection id -> { key, result }
const held = {}; // collection id -> true: keep showing the cached result after an edit here
const SHOW = 5; // cards shown before "Show more"
let latest = 0; // request counter: an older, slower answer never replaces a newer one
let view = "images"; // how suggested cards are shown: "images" or "list"
const BALANCE = ["Competitive", "Mostly competitive", "Balanced", "Mostly on theme", "On theme"];
let balance = Number(localStorage.getItem("rhysticdb.balance") ?? 2); // index into BALANCE
if (!(balance >= 0 && balance < BALANCE.length)) balance = 2;
const themeWeight = () => balance / (BALANCE.length - 1);

/** Label for the page's Show list / Show images button while this tab is open. */
export const suggestionViewLabel = () => (view === "images" ? "Show list" : "Show images");
export function toggleSuggestionView() {
  view = view === "images" ? "list" : "images";
}
/** Called when the user switches tabs: edits made meanwhile should now be taken into account. */
export function releaseSuggestions(collectionId) {
  delete held[collectionId];
}

/** The most similar tournament lists, each linking to its page and to a comparison. */
function similarLists(neighbours, collectionId) {
  const rows = neighbours.filter((n) => n.deck);
  if (!rows.length) return "";
  const items = rows
    .map((n) => {
      const d = n.deck;
      return `<li><a href="#/meta/deck/${d.id}">${esc(d.player_name || "Unknown player")}</a>
        <span class="muted small">${esc(d.name || "")}, ${esc(d.start_date || "")}${d.archetype ? `, ${esc(d.archetype)}` : ""};
        ${pct(n.similarity)} similar${n.copies > 1 ? `, ${n.copies} near-identical lists` : ""}</span>
        <a class="small" href="#/compare/c:${collectionId}/m:${d.id}">compare</a></li>`;
    })
    .join("");
  return `<details class="similar-lists"><summary class="small">The ${rows.length} most similar tournament lists</summary><ul>${items}</ul></details>`;
}

function synergyWords(v) {
  if (v == null) return "not enough data";
  if (v >= 0.4) return "very coherent: these cards are usually played together";
  if (v >= 0.2) return "coherent";
  if (v >= 0) return "loose: some cards rarely meet in competitive decks";
  return "mixed: cards from decks that usually don't overlap";
}


const GRADES = {
  ok: `<svg class="grade ok" viewBox="0 0 24 24" role="img" aria-label="fine"><circle cx="12" cy="12" r="11"/><path d="M6.5 12.5l3.5 3.5 7.5-8"/></svg>`,
  increase: `<svg class="grade warn" viewBox="0 0 24 24" role="img" aria-label="increase"><path d="M12 3 22 20H2z"/></svg>`,
  reduce: `<svg class="grade warn" viewBox="0 0 24 24" role="img" aria-label="reduce"><path d="M12 21 2 4h20z"/></svg>`,
};

function manaTile({ icon: name, title, grade, gradeTitle, you, target, targetLabel, text }) {
  return `<div class="mana-tile ${grade === "ok" ? "" : "needs"}">
    <div class="mana-top">
      ${icon(name, "mana-icon")}
      <div class="frac" title="you / ${targetLabel}"><span class="num">${you}</span><span class="slash"></span><span class="den">${target}</span><span class="den-label">${targetLabel}</span></div>
    </div>
    <div class="mana-title"><span>${esc(title)}</span><span title="${esc(gradeTitle)}">${GRADES[grade]}</span></div>
    <p class="small">${text}</p>
  </div>`;
}

function manaAction(name, title, why, body) {
  return `<div class="gap mana-action"><div class="gap-head">${icon(name, "ms big")}<strong>${esc(title)}</strong></div><p class="muted small">${why}</p>${body}</div>`;
}

function deckKey(collection, fmt) {
  const main = collection.cards
    .filter((c) => c.board === "main")
    .map((c) => `${c.oracle_id}:${c.quantity}`)
    .sort();
  return `${fmt}|${themeWeight()}|${main.join(",")}`;
}

export async function renderSuggestions(panel, collection, apply) {
  const fmt = chosenFormat[collection.id] || collection.format || "";
  const key = deckKey(collection, fmt);
  const cached = cache[collection.id];
  let r = cached && (cached.key === key || held[collection.id]) ? cached.result : null;
  if (!r) {
    panel.innerHTML = `<p class="muted">Analysing competitive decks... The first time after the server starts can take up to half a minute.</p>`;
    const mine = ++latest;
    try {
      const q = new URLSearchParams({ theme: themeWeight() });
      if (fmt) q.set("format", fmt);
      r = await api(`/api/collections/${collection.id}/suggestions?${q}`);
    } catch (e) {
      if (mine === latest) panel.innerHTML = `<p class="error">${esc(e.message)}</p>`;
      return;
    }
    if (mine !== latest || !panel.isConnected) return; // the page moved on meanwhile
    cache[collection.id] = { key, result: r };
  }
  draw(panel, collection, apply, r, cache[collection.id].key !== key);
}

function draw(panel, collection, apply, r, stale) {
  const formatPicker = r.formats_with_data.length
    ? `<label>Compare with <select id="sugg-format">
        ${r.formats_with_data.map((f) => `<option value="${f}" ${f === r.format ? "selected" : ""}>${esc(formatName(f))}</option>`).join("")}
        ${r.formats_with_data.includes(r.format) ? "" : `<option value="" selected>choose a format</option>`}
      </select> decks</label>`
    : "";
  const balancePicker = `<label class="balance" title="How suggestions are ranked: by what tournament decks play with cards like yours, by what your deck is about, or a mix">
      Suggestions <span class="muted small">competitive</span>
      <input type="range" id="sugg-balance" min="0" max="${BALANCE.length - 1}" step="1" value="${balance}" />
      <span class="muted small">on theme</span> <strong id="balance-label">${BALANCE[balance]}</strong></label>`;

  if (!r.available) {
    panel.innerHTML = `
      <div class="row toolbar">${formatPicker}</div>
      <div class="banner">No tournament decklists ${r.format ? `for ${esc(formatName(r.format))} ` : ""}yet. In <code>backend/</code> run
        <code>uv run python -m rhysticdb.meta import-archive --format ${esc(r.format || "modern")}</code>
        (no key needed), or <code>import-topdeck</code> with a TopDeck.gg key, then reload.</div>`;
    bindPicker();
    return;
  }
  if (r.empty) {
    panel.innerHTML = `<div class="row toolbar">${formatPicker}</div><p class="muted">Add some cards to the main deck first.</p>`;
    bindPicker();
    return;
  }

  const isDeck = collection.kind === "deck";
  const addButtons = isDeck
    ? `<button data-add="main" title="Add one copy to the main deck">+ Main</button><button data-add="side" class="secondary" title="Add one copy to the sideboard">+ Side</button>`
    : `<button data-add="main" title="Add to the cube">+ Add</button>`;
  const cutButtons = (qty) =>
    `${qty > 1 ? `<button data-cut="1" class="secondary" title="Remove one copy">-1</button>` : ""}<button data-cut="all" class="secondary" title="Remove from the main deck">Remove</button>`;

  const inMain = (oid) =>
    collection.cards.filter((c) => c.oracle_id === oid && c.board === "main").reduce((n, c) => n + c.quantity, 0);
  const fitText = (v) => (v == null ? "" : `<span class="muted small" title="Average synergy (NPMI) with your other cards">fit ${v.toFixed(2)}</span>`);
  const topText = (v) => (v == null ? "?" : v < 0.1 ? "&lt;0.1%" : v < 10 ? `${v.toFixed(1)}%` : `${Math.round(v)}%`);
  // Why a card is suggested: where it ranks on both sides, and what it shares with the theme.
  const rankText = (c) =>
    c.competitive == null
      ? ""
      : `<div class="muted small" title="Rank among all cards you could add: by competitive fit, and by closeness to your deck's theme">competitive top ${topText(c.competitive)} &middot; theme top ${topText(c.on_theme)}</div>
         ${c.shares?.length ? `<div class="muted small">shares ${c.shares.map(esc).join(", ")}</div>` : ""}`;
  const coreChip = (c) => (c.core ? ` <span class="chip theme" title="One of your theme's core cards: suggested for cutting last">theme</span>` : "");
  const nameLink = (c) => `<a href="#" data-details>${esc(c.name)}</a>`;

  // One block of cards, as image tiles or list rows, the first few and the rest behind
  // "Show more". kind "cut": the deck's own cards (with -1 / Remove); "add": cards to add.
  // `info(c)` gives the small text under the name.
  function cardsBlock(cards, kind, info) {
    if (!cards.length) return `<p class="muted small">No cards found for this one.</p>`;
    const buttons = (c) => {
      const n = inMain(c.oracle_id);
      if (kind === "cut") return n ? cutButtons(n) : `<span class="muted small">removed</span>`;
      return `${n ? `<span class="chip" title="Copies in your main deck now">in deck x${n}</span>` : ""}${addButtons}`;
    };
    const qty = (c) => (kind === "cut" ? ` <span class="muted small">x${inMain(c.oracle_id)}</span>` : "");
    const hide = (i) => (i >= SHOW ? "hidden" : "");
    const items =
      view === "images"
        ? cards
            .map(
              (c, i) => `<div class="tile sugg" data-oid="${esc(c.oracle_id)}" ${hide(i)}>
                ${c.image_normal ? `<img src="${esc(c.image_normal)}" alt="${esc(c.name)}" loading="lazy" data-details />` : `<div class="noimg" data-details>${esc(c.name)}</div>`}
                <div class="sugg-why"><div><strong>${esc(c.name)}</strong>${qty(c)}</div>${info(c)}</div>
                <div class="tile-bar"><span class="spacer"></span>${buttons(c)}</div>
              </div>`,
            )
            .join("")
        : cards
            .map((c, i) => `<li data-oid="${esc(c.oracle_id)}" ${hide(i)}>${nameLink(c)}${qty(c)} ${info(c)}<span class="spacer"></span>${buttons(c)}</li>`)
            .join("");
    const wrap = view === "images" ? `<section class="grid">${items}</section>` : `<ul class="card-list">${items}</ul>`;
    const more = cards.length > SHOW ? `<button class="link-button" data-more>Show ${cards.length - SHOW} more</button>` : "";
    return wrap + more;
  }

  const direction = (g) =>
    g.direction === "reduce"
      ? `<span class="chip dir reduce" title="You have more than most similar decks">&darr; Reduce</span>`
      : `<span class="chip dir increase" title="You have fewer than most similar decks">&uarr; Increase</span>`;
  const similarTags = (g) =>
    g.same_as.length ? ` <span class="muted small" title="${esc(g.same_as.join(", "))}">+${g.same_as.length} similar tag${g.same_as.length > 1 ? "s" : ""}</span>` : "";

  const gaps = r.gaps || [];
  const gapItems = gaps
    .map((g, i) => {
      const why =
        g.direction === "reduce"
          ? g.key === "mv"
            ? "Your most expensive spells, highest first:"
            : "Your cards of this kind, the ones least connected to the rest of your deck first (your theme's core cards last):"
          : g.key === "mv"
            ? "Pricier spells that fit your deck:"
            : "Cards of this kind that fit your deck, best first:";
      const info =
        g.direction === "reduce"
          ? (c) => `${fitText(c.fit)}${coreChip(c)}`
          : (c) =>
              `${c.similar_lists ? `<div class="muted small">in ${c.similar_lists} similar lists</div>` : rankText(c)}
               ${c.because?.length ? `<div class="muted small">with ${c.because.map(esc).join(", ")}</div>` : ""}`;
      return `<li class="gap" data-gap="${i}">
        <div class="gap-head">
          <span class="gap-num">${i + 1}.</span> ${direction(g)}
          <strong>${esc(g.label)}</strong>${similarTags(g)}
          <span class="spacer"></span>
          <span class="small">you <strong>${g.you}</strong>, typical ${g.typical} <span class="muted">(${g.low} to ${g.high})</span></span>
        </div>
        <p class="muted small">${why}</p>
        ${cardsBlock(g.cards, g.direction === "reduce" ? "cut" : "add", info)}
      </li>`;
    })
    .join("");
  const cmp = r.comparison;
  const gapSection = `
    <h3>Top ${gaps.length || ""} suggestions</h3>
    <p class="muted small">Where your deck differs most from the ${cmp.neighbours.length} most similar tournament lists (median similarity ${cmp.median_similarity ?? "n/a"}),
      per ${cmp.per} cards. "Typical" is their median and the range their middle half. Tags come from Scryfall Tagger.</p>
    ${gaps.length ? `<ol class="gaps" id="gaps">${gapItems}</ol>` : `<p>Your deck is within the typical range of similar decks on everything we measure.</p>`}
    ${similarLists(cmp.neighbours, collection.id)}`;

  // Mana base: a row of tiles (lands, then one per colour), each with an icon, a grade mark,
  // "you / target" in large type and the explanation; lands to add or cut sit below the row.
  const mana = r.mana;
  let manaSection = "";
  if (mana) {
    const L = mana.lands;
    const f = L.formula;
    const addInfo = (c) => `<div class="small">${c.makes ? `<span class="muted">makes</span> ${manaCost(c.makes.split("").map((x) => `{${x}}`).join(""))}` : ""} ${fitText(c.fit)}</div>`;
    const cutInfo = (c) => fitText(c.fit);
    const cap = (t) => t[0].toUpperCase() + t.slice(1);

    const tiles = [];
    const actions = [];
    tiles.push(
      manaTile({
        icon: "Land",
        title: "Lands",
        grade: L.direction || "ok",
        gradeTitle: L.direction ? `${cap(L.direction)} to about ${L.recommended}` : "Within 1 of the recommendation",
        you: L.you,
        target: L.recommended ?? "?",
        targetLabel: "recommended",
        text: f
          ? `Similar decks play ${L.typical ?? "?"}. Fitted on ${f.lists.toLocaleString()} ${esc(formatName(r.format))} lists, per 60 cards:
             ${f.intercept} + ${f.per_mv} &times; average mana value (yours ${L.average_mv}) ${f.per_helper < 0 ? "&minus;" : "+"} ${Math.abs(f.per_helper)} &times; cheap card draw and ramp
             (yours ${L.helpers}), scaled to your ${mana.size} cards.`
          : `Similar decks play ${L.typical ?? "?"}.`,
      }),
    );
    if (L.direction) {
      actions.push(
        manaAction("Land", `${cap(L.direction)} lands`, L.direction === "reduce" ? "Your lands, the ones least connected to the rest of your deck first:" : "Lands that make your colours, the ones tournament decks play with yours first:",
          cardsBlock(L.cards, L.direction === "reduce" ? "cut" : "add", L.direction === "reduce" ? cutInfo : addInfo)),
      );
    }
    for (const c of mana.colors) {
      tiles.push(
        manaTile({
          icon: c.color,
          title: `${cap(c.name)} sources`,
          grade: c.short ? "increase" : "ok",
          gradeTitle: c.short ? "Add sources of this colour" : "Enough sources",
          you: c.sources,
          target: c.needed ?? "&infin;",
          targetLabel: "needed",
          text: `Most demanding: <a href="#" class="demanding" data-details data-oid="${esc(c.card.oracle_id)}">${esc(c.card.name)}</a> ${manaCost(c.cost)},
            turn ${c.turn}. <strong>${pct(c.chance)}</strong> chance to cast it on curve when you hit your land drops (target 90%).
            ${c.needed == null ? "Even if every land made this colour, that wouldn't be enough." : ""}`,
        }),
      );
      if (c.short) {
        actions.push(
          manaAction(c.color, `More ${c.name} sources`, `Lands to add (they make ${c.name} and only your colours):`, cardsBlock(c.add, "add", addInfo)) +
            (c.cut.length ? `<div class="mana-action-sub"><p class="muted small">Lands to cut to make room (basics first):</p>${cardsBlock(c.cut, "cut", cutInfo)}</div>` : ""),
        );
      }
    }
    manaSection = `
      <h3>Mana base</h3>
      <div class="mana-tiles">${tiles.join("")}</div>
      ${actions.join("")}
      <p class="muted small">Coloured sources follow Frank Karsten's method: enough lands of a colour for a 90% chance to cast your most demanding spell of that colour on curve,
        on the play, when you hit your land drops. Only lands count (fetch lands for the colours they find), not mana creatures.</p>`;
  }

  // General suggestions: competitive fit and theme, balanced by the slider.
  const sugg = r.suggestions;
  const suggInfo = (s) => `
    ${s.because.length ? `<div class="small">Played with your ${s.because.map((b) => `<strong>${esc(b)}</strong>`).join(", ")}</div>` : ""}
    ${s.fills.length ? `<div class="chips">${s.fills.map((f) => `<span class="chip dir increase" title="Your deck has fewer of these than similar decks">&uarr; ${esc(f)}</span>`).join("")}</div>` : ""}
    ${rankText(s)}
    <div class="muted small">${s.decks ? `in ${s.decks.toLocaleString()} tournament decks (${pct(s.share, 1)})` : "in no tournament deck"}</div>`;
  const suggSection = `
    <h3>More cards that fit your deck</h3>
    <p class="muted small">Ranked on two sides, mixed by the slider at the top (now: ${BALANCE[balance].toLowerCase()}).
      <strong>Competitive</strong>: how much tournament decks play the card together with yours ("played with" names your cards that pull it in most).
      <strong>Theme</strong>: how close the card is to what your deck is about (rules text, creature types, tags), so cards no tournament deck plays can show up too.
      Only cards in your colours. A chip means it also fills one of the gaps above.</p>
    ${sugg.length ? cardsBlock(sugg, "add", suggInfo) : `<p class="muted">No suggestions yet.</p>`}
    ${r.unplayed.length ? `<p class="muted small">No tournament deck plays ${r.unplayed.map((c) => esc(c.name)).join(", ")}, so they don't steer the competitive side, but they count fully for your theme. That's normal for niche cards.</p>` : ""}`;

  // The deck's theme: what it is about, its core cards and the differences kept on purpose.
  const th = r.theme;
  const themeBlock = th
    ? `<div class="arch-card theme-card">
        <div class="muted small">Your deck's theme</div>
        <div class="chips">${th.features.map((f) => `<span class="chip theme">${esc(f)}</span>`).join("")}</div>
        <p class="small">Core cards (your most on-theme spells): ${th.core.map((c) => `<a href="#" class="demanding" data-details data-oid="${esc(c.oracle_id)}">${esc(c.name)}</a>`).join(" ")}</p>
        ${
          th.kept?.length
            ? `<p class="small">Similar tournament decks play fewer of these, but they are your theme, so they are not suggested as cuts:
                ${th.kept.map((k) => `<strong>${esc(k.label)}</strong> <span class="muted">(you ${k.you}, typical ${k.typical})</span>`).join(", ")}.</p>`
            : ""
        }
        ${balance === 0 ? `<p class="muted small">The slider is on Competitive, so your theme isn't protected from cuts and doesn't steer suggestions.</p>` : ""}
      </div>`
    : "";

  // Deck analysis: synergy and the archetype prediction.
  const syn = r.synergy;
  const arch = r.archetypes || [];
  const best = arch[0];
  let archBlock;
  if (!best) {
    archBlock = `<p class="muted small">No archetypes for ${esc(formatName(r.format))} yet. In <code>backend/</code> run <code>uv run python -m rhysticdb.meta archetypes --format ${esc(r.format)}</code> to find them.</p>`;
  } else {
    const wr = best.win_rate;
    const mu = best.matchups;
    const muList = (rows) =>
      rows.map((m) => `<li><a href="#/meta/${esc(r.format)}/a/${m.id}">${esc(m.label)}</a> <span class="muted small">${pct(m.win_rate)} over ${m.games} games</span></li>`).join("");
    const missing = best.cards.filter((c) => !c.in_deck && c.share >= 0.5);
    archBlock = `
      <div class="arch-card">
        <div class="arch-head">
          <div>
            <div class="muted small">Closest archetype</div>
            <div class="arch-name"><a href="#/meta/${esc(r.format)}/a/${best.id}">${esc(best.label)}</a>
              ${best.fits ? `<span class="chip strong" title="As similar as the archetype's own decks">fits</span>` : `<span class="chip" title="Closest, but less similar than most of its decks">loose match</span>`}</div>
            <div class="muted small">${pct(best.similarity)} similar; ${pct(best.share, 1)} of tournament decks; you play ${best.cards.filter((c) => c.in_deck).length} of its ${best.cards.length} typical cards</div>
          </div>
          ${
            wr
              ? `<div class="tile-stat" title="Swiss rounds only, mirrors left out, draws count as half a win. 95% interval ${pct(wr.interval[0], 1)} to ${pct(wr.interval[1], 1)}">
                  <div class="tile-value">${pct(wr.win_rate, 1)}</div><div class="tile-label">win rate over ${wr.games.toLocaleString()} games<br />(${pct(wr.interval[0], 1)} to ${pct(wr.interval[1], 1)})</div></div>`
              : ""
          }
        </div>
        ${mu && mu.best.length ? `<div class="matchups"><div><h4>Best matchups</h4><ul>${muList(mu.best)}</ul></div><div><h4>Worst matchups</h4><ul>${muList(mu.worst)}</ul></div></div>` : ""}
        ${!best.fits ? `<p class="small">Your deck isn't much like any tournament archetype, which is normal for a niche deck, so read its numbers as a rough guide.</p>` : ""}
        ${missing.length ? `<details><summary class="small">${missing.length} cards most ${esc(best.label)} decks play that yours doesn't</summary>
            ${cardsBlock(missing, "add", (c) => `<span class="muted small">in ${pct(c.share)} of its decks</span>`)}</details>` : ""}
        ${arch.length > 1 ? `<p class="muted small">Next closest: ${arch.slice(1).map((a) => `<a href="#/meta/${esc(r.format)}/a/${a.id}">${esc(a.label)}</a> (${pct(a.similarity)})`).join(", ")}.</p>` : ""}
        <p class="small"><a href="#/compare/c:${collection.id}/a:${esc(r.format)}:${best.id}">Compare what your deck does with ${esc(best.label)}</a></p>
      </div>
      <p class="muted small">Archetypes are groups of tournament decks with mostly the same cards, found automatically from the decklists. Win rates come from Swiss rounds of the imported events
        (mirrors left out, draws count as half a win) and are pulled towards 50% when there are few games. The archive ends in June 2025, so later bans aren't reflected.</p>`;
  }

  // The full measurement table, for reference.
  const allRows = cmp.rows
    .map(
      (row) => `<tr class="${row.outside ? "off" : ""}">
        <td>${esc(row.label)}${similarTags(row)}</td>
        <td class="num">${row.you}</td><td class="num">${row.typical}</td><td class="num muted">${row.low} to ${row.high}</td>
        <td>${row.outside ? (row.you > row.high ? "&darr; Reduce" : "&uarr; Increase") : "typical"}</td>
      </tr>`,
    )
    .join("");


  panel.innerHTML = `
    <div class="row toolbar">${formatPicker}${balancePicker}</div>
    <h3>Deck analysis</h3>
    <div class="tiles">
      <div class="tile-stat" title="Average normalised pointwise mutual information of the deck's card pairs, from -1 to 1"><div class="tile-value">${syn.synergy == null ? "n/a" : syn.synergy.toFixed(2)}</div><div class="tile-label">synergy: ${synergyWords(syn.synergy)}</div></div>
      <div class="tile-stat"><div class="tile-value">${Math.round(syn.coverage * 100)}%</div><div class="tile-label">of card pairs seen in tournament decks</div></div>
      ${r.playstyle ? `<div class="tile-stat" title="${esc(Object.entries(r.playstyle.scores).map(([k, v]) => `${k} ${v}`).join(", "))} (a style needs 1.5; else Midrange)"><div class="tile-value">${esc(r.playstyle.style)}</div><div class="tile-label">playstyle, judged against ${esc(formatName(r.format))} archetypes</div></div>` : ""}
      <div class="tile-stat"><div class="tile-value">${r.decks.toLocaleString()}</div><div class="tile-label">${esc(formatName(r.format))} decklists compared</div></div>
    </div>
    ${themeBlock}
    ${archBlock}
    ${gapSection}
    ${manaSection}
    ${suggSection}
    <details class="all-rows"><summary>All measurements compared with similar decks</summary>
      <table class="data cmp"><thead><tr><th>What</th><th>You</th><th>Typical</th><th>Range</th><th></th></tr></thead><tbody>${allRows}</tbody></table>
    </details>
    ${creditHtml(r.sources, "Tags from Scryfall Tagger.")}
    ${stale ? `<div class="recalc"><span>Your deck changed since these suggestions were made.</span><button id="recalc">Recalculate suggestions</button></div>` : ""}`;

  bindPicker();

  async function change(promise, message) {
    try {
      const detail = await promise;
      toast(message);
      held[collection.id] = true; // keep this result on screen until the user asks
      apply(detail.collection || detail); // re-renders the page: drawn again from the cache
    } catch (err) {
      toast(err.message, "error");
    }
  }
  const addCard = (oid, board) =>
    change(api(`/api/collections/${collection.id}/cards`, { method: "POST", body: { oracle_id: oid, board, quantity: 1 } }), `Added ${nameOf(oid)}`);
  function cutCard(oid, how) {
    const card = collection.cards.find((c) => c.oracle_id === oid && c.board === "main");
    if (!card) return;
    const url = `/api/collections/${collection.id}/cards/main/${encodeURIComponent(oid)}`;
    if (how === "all" || card.quantity <= 1) change(api(url, { method: "DELETE" }), `Removed ${card.name}`);
    else change(api(url, { method: "PATCH", body: { quantity: card.quantity - 1 } }), `${card.name}: ${card.quantity - 1} left`);
  }
  function manaCards() {
    if (!mana) return [];
    return [...mana.lands.cards, ...mana.colors.flatMap((c) => [c.card, ...c.add, ...c.cut])];
  }
  function allCards() {
    return [...sugg, ...gaps.flatMap((g) => g.cards), ...(best ? best.cards : []), ...manaCards(), ...(th ? th.core : [])];
  }
  function nameOf(oid) {
    return allCards().find((c) => c.oracle_id === oid)?.name || "card";
  }
  function details(oid) {
    const own = collection.cards.find((c) => c.oracle_id === oid);
    const s = allCards().find((c) => c.oracle_id === oid) || { oracle_id: oid, name: nameOf(oid) };
    openCardModal(own || { oracle_id: oid, name: s.name, image_normal: s.image_normal });
  }

  panel.onclick = (e) => {
    if (e.target.closest("#recalc")) {
      delete held[collection.id];
      renderSuggestions(panel, collection, apply);
      return;
    }
    const more = e.target.closest("[data-more]");
    if (more) {
      more.previousElementSibling.querySelectorAll("[hidden]").forEach((el) => (el.hidden = false));
      more.remove();
      return;
    }
    const item = e.target.closest("[data-oid]");
    if (!item) return;
    const oid = item.dataset.oid;
    const add = e.target.closest("[data-add]");
    const cut = e.target.closest("[data-cut]");
    if (add) addCard(oid, add.dataset.add);
    else if (cut) cutCard(oid, cut.dataset.cut);
    else if (e.target.closest("[data-details]")) {
      e.preventDefault();
      details(oid);
    }
  }; // onclick, not addEventListener: a format change redraws into the same panel

  function bindPicker() {
    panel.querySelector("#sugg-format")?.addEventListener("change", (e) => {
      chosenFormat[collection.id] = e.target.value;
      renderSuggestions(panel, collection, apply);
    });
    const slider = panel.querySelector("#sugg-balance");
    slider?.addEventListener("input", () => (panel.querySelector("#balance-label").textContent = BALANCE[slider.value]));
    slider?.addEventListener("change", () => {
      balance = Number(slider.value);
      localStorage.setItem("rhysticdb.balance", String(balance));
      delete held[collection.id]; // a new balance means new suggestions, edits included
      renderSuggestions(panel, collection, apply);
    });
  }
}
