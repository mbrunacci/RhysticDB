// Suggestions tab, top to bottom:
//   1. Deck analysis: synergy, the closest archetype and how that archetype does in tournaments.
//   2. Top suggestions: the biggest differences from the most similar tournament lists, each
//      with the cards that act on it (your cards to cut, or cards to add).
//   3. More cards that fit: cards competitive decks play together with yours.
// Data: imported tournaments. Results are kept per deck and only recalculated when the main
// deck or the format changes.
import { api } from "../api.js";
import { formatName } from "../state.js";
import { esc, openCardModal, toast } from "../ui.js";

const chosenFormat = {}; // collection id -> format picked here when the deck has none
const cache = {}; // collection id -> { key, result }
const SHOW = 5; // cards shown before "Show more"
let latest = 0; // request counter: an older, slower answer never replaces a newer one

function synergyWords(v) {
  if (v == null) return "not enough data";
  if (v >= 0.4) return "very coherent: these cards are usually played together";
  if (v >= 0.2) return "coherent";
  if (v >= 0) return "loose: some cards rarely meet in competitive decks";
  return "mixed: cards from decks that usually don't overlap";
}

const pct = (v, digits = 0) => (v == null ? "n/a" : `${(v * 100).toFixed(digits)}%`);

function deckKey(collection, fmt) {
  const main = collection.cards
    .filter((c) => c.board === "main")
    .map((c) => `${c.oracle_id}:${c.quantity}`)
    .sort();
  return `${fmt}|${main.join(",")}`;
}

export async function renderSuggestions(panel, collection, apply) {
  const fmt = chosenFormat[collection.id] || collection.format || "";
  const key = deckKey(collection, fmt);
  let r = cache[collection.id]?.key === key ? cache[collection.id].result : null;
  if (!r) {
    panel.innerHTML = `<p class="muted">Analysing competitive decks... The first time after the server starts can take up to half a minute.</p>`;
    const mine = ++latest;
    try {
      const q = fmt ? `?format=${encodeURIComponent(fmt)}` : "";
      r = await api(`/api/collections/${collection.id}/suggestions${q}`);
    } catch (e) {
      if (mine === latest) panel.innerHTML = `<p class="error">${esc(e.message)}</p>`;
      return;
    }
    if (mine !== latest || !panel.isConnected) return; // the page moved on meanwhile
    cache[collection.id] = { key, result: r };
  }
  draw(panel, collection, apply, r);
}

function draw(panel, collection, apply, r) {
  const formatPicker = r.formats_with_data.length
    ? `<label>Compare with <select id="sugg-format">
        ${r.formats_with_data.map((f) => `<option value="${f}" ${f === r.format ? "selected" : ""}>${esc(formatName(f))}</option>`).join("")}
        ${r.formats_with_data.includes(r.format) ? "" : `<option value="" selected>choose a format</option>`}
      </select> decks</label>`
    : "";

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

  // Cards in a list: the first few, the rest behind a "Show more" button.
  function cardList(cards, row) {
    if (!cards.length) return `<p class="muted small">No cards found for this one.</p>`;
    const items = cards.map((c, i) => `<li data-oid="${esc(c.oracle_id)}" ${i >= SHOW ? "hidden" : ""}>${row(c)}</li>`).join("");
    const more = cards.length > SHOW ? `<button class="link-button" data-more>Show ${cards.length - SHOW} more</button>` : "";
    return `<ul class="card-list">${items}</ul>${more}`;
  }
  const nameLink = (c) => `<a href="#" data-details>${esc(c.name)}</a>`;
  const fitText = (v) => (v == null ? "" : `<span class="muted small" title="Average synergy (NPMI) with your other cards">fit ${v.toFixed(2)}</span>`);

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
            : "Your cards of this kind, the ones least connected to the rest of your deck first:"
          : g.key === "mv"
            ? "Pricier spells that fit your deck:"
            : "Cards of this kind that fit your deck, best fit first:";
      const row =
        g.direction === "reduce"
          ? (c) => `${nameLink(c)} <span class="muted small">x${c.quantity}</span> ${fitText(c.fit)}<span class="spacer"></span>${cutButtons(c.quantity)}`
          : (c) =>
              `${nameLink(c)} ${fitText(c.fit)}${c.similar_lists ? ` <span class="muted small">in ${c.similar_lists} similar lists</span>` : ""}
               ${c.because?.length ? `<span class="muted small">with ${c.because.map(esc).join(", ")}</span>` : ""}<span class="spacer"></span>${addButtons}`;
      return `<li class="gap" data-gap="${i}">
        <div class="gap-head">
          <span class="gap-num">${i + 1}.</span> ${direction(g)}
          <strong>${esc(g.label)}</strong>${similarTags(g)}
          <span class="spacer"></span>
          <span class="small">you <strong>${g.you}</strong>, typical ${g.typical} <span class="muted">(${g.low} to ${g.high})</span></span>
        </div>
        <p class="muted small">${why}</p>
        ${cardList(g.cards, row)}
      </li>`;
    })
    .join("");
  const cmp = r.comparison;
  const gapSection = `
    <h3>Top ${gaps.length || ""} suggestions</h3>
    <p class="muted small">Where your deck differs most from the ${cmp.neighbours.length} most similar tournament lists (median similarity ${cmp.median_similarity ?? "n/a"}),
      per ${cmp.per} cards. "Typical" is their median and the range their middle half. Tags come from Scryfall Tagger.</p>
    ${gaps.length ? `<ol class="gaps" id="gaps">${gapItems}</ol>` : `<p>Your deck is within the typical range of similar decks on everything we measure.</p>`}`;

  // General suggestions: what decks play together with your cards.
  const sugg = r.suggestions;
  const tiles = sugg
    .map(
      (s, i) => `
      <div class="tile sugg" data-oid="${esc(s.oracle_id)}" ${i >= SHOW ? "hidden" : ""}>
        ${s.image_normal ? `<img src="${esc(s.image_normal)}" alt="${esc(s.name)}" loading="lazy" data-details />` : `<div class="noimg" data-details>${esc(s.name)}</div>`}
        <div class="sugg-why">
          <div><strong>${esc(s.name)}</strong></div>
          ${s.because.length ? `<div class="small">Played with your ${s.because.map((b) => `<strong>${esc(b.name)}</strong>`).join(", ")}</div>` : ""}
          ${s.fills.length ? `<div class="chips">${s.fills.map((f) => `<span class="chip dir increase" title="Your deck has fewer of these than similar decks">&uarr; ${esc(f)}</span>`).join("")}</div>` : ""}
          <div class="muted small">in ${s.decks.toLocaleString()} decks (${pct(s.share, 1)})</div>
        </div>
        <div class="tile-bar"><span class="have" title="Average synergy (NPMI) with your cards">fit ${s.score.toFixed(2)}</span><span class="spacer"></span>${addButtons}</div>
      </div>`,
    )
    .join("");
  const suggSection = `
    <h3>More cards that fit your deck</h3>
    <p class="muted small">Picked only from which cards tournament decks play together with yours (no tags involved): "fit" is a card's average synergy with your cards,
      and "played with" names the cards of yours that pull it in most. A chip means it also fills one of the gaps above.</p>
    ${sugg.length ? `<section class="grid" id="sugg-grid">${tiles}</section>${sugg.length > SHOW ? `<button class="link-button" data-more-tiles>Show ${sugg.length - SHOW} more</button>` : ""}` : `<p class="muted">No suggestions yet: none of these cards appear together in the imported decks.</p>`}
    ${r.unplayed.length ? `<p class="muted small">No tournament deck plays ${r.unplayed.map((c) => esc(c.name)).join(", ")}, so they don't steer these picks. That's normal for niche cards.</p>` : ""}`;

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
      rows.map((m) => `<li>${esc(m.label)} <span class="muted small">${pct(m.win_rate)} over ${m.games} games</span></li>`).join("");
    const missing = best.cards.filter((c) => !c.in_deck && c.share >= 0.5);
    archBlock = `
      <div class="arch-card">
        <div class="arch-head">
          <div>
            <div class="muted small">Closest archetype</div>
            <div class="arch-name">${esc(best.label)}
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
            <ul class="card-list" id="arch-missing">${missing.map((c) => `<li data-oid="${esc(c.oracle_id)}">${nameLink(c)} <span class="muted small">in ${pct(c.share)} of its decks</span><span class="spacer"></span>${addButtons}</li>`).join("")}</ul></details>` : ""}
        ${arch.length > 1 ? `<p class="muted small">Next closest: ${arch.slice(1).map((a) => `${esc(a.label)} (${pct(a.similarity)})`).join(", ")}.</p>` : ""}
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

  const credits = r.sources
    .map((s) => `${s.url ? `<a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.name)}</a>` : esc(s.name)} (${s.events} events, ${esc(s.first || "?")} to ${esc(s.last || "?")})`)
    .join("; ");

  panel.innerHTML = `
    <div class="row toolbar">${formatPicker}</div>
    <h3>Deck analysis</h3>
    <div class="tiles">
      <div class="tile-stat" title="Average normalised pointwise mutual information of the deck's card pairs, from -1 to 1"><div class="tile-value">${syn.synergy == null ? "n/a" : syn.synergy.toFixed(2)}</div><div class="tile-label">synergy: ${synergyWords(syn.synergy)}</div></div>
      <div class="tile-stat"><div class="tile-value">${Math.round(syn.coverage * 100)}%</div><div class="tile-label">of card pairs seen in tournament decks</div></div>
      <div class="tile-stat"><div class="tile-value">${r.decks.toLocaleString()}</div><div class="tile-label">${esc(formatName(r.format))} decklists compared</div></div>
    </div>
    ${archBlock}
    ${gapSection}
    ${suggSection}
    <details class="all-rows"><summary>All measurements compared with similar decks</summary>
      <table class="data cmp"><thead><tr><th>What</th><th>You</th><th>Typical</th><th>Range</th><th></th></tr></thead><tbody>${allRows}</tbody></table>
    </details>
    <p class="muted small">Decklists: ${credits}. Data provided by these sources; tags from Scryfall Tagger.</p>`;

  bindPicker();

  async function change(promise, message) {
    try {
      const detail = await promise;
      toast(message);
      apply(detail.collection || detail); // re-renders the page, which refreshes the suggestions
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
  function nameOf(oid) {
    const all = [...sugg, ...gaps.flatMap((g) => g.cards), ...(best ? best.cards : [])];
    return all.find((c) => c.oracle_id === oid)?.name || "card";
  }
  function details(oid) {
    const own = collection.cards.find((c) => c.oracle_id === oid);
    const all = [...sugg, ...gaps.flatMap((g) => g.cards)];
    const s = all.find((c) => c.oracle_id === oid) || { oracle_id: oid, name: nameOf(oid) };
    openCardModal(own || { oracle_id: oid, name: s.name, image_normal: s.image_normal });
  }

  panel.onclick = (e) => {
    const more = e.target.closest("[data-more]");
    if (more) {
      more.previousElementSibling.querySelectorAll("li[hidden]").forEach((li) => (li.hidden = false));
      more.remove();
      return;
    }
    if (e.target.closest("[data-more-tiles]")) {
      panel.querySelectorAll("#sugg-grid .tile[hidden]").forEach((t) => (t.hidden = false));
      e.target.closest("[data-more-tiles]").remove();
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
  }
}
