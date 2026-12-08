// Card search (Scryfall syntax) with "+" buttons that add to the active collection.
import { api } from "../api.js";
import { activeCounts, formatName, onActiveChange, setActive, state } from "../state.js";
import { cardDetailsHtml, esc, openModal, toast } from "../ui.js";

// Kept between visits so going to a deck and back doesn't lose the results.
const memory = { query: "", legalOnly: true, results: [], page: 1, hasMore: false, total: 0 };

export function renderSearch(root) {
  root.innerHTML = `
    <section class="panel">
      <form id="search-form" class="row">
        <input id="q" placeholder='Scryfall search, e.g. t:creature o:"draw a card" mv<=2' value="${esc(memory.query)}" autofocus />
        <button>Search</button>
      </form>
      <div class="row small">
        <label id="legal-wrap" hidden><input type="checkbox" id="legal" ${memory.legalOnly ? "checked" : ""} />
          Only cards legal in <strong id="legal-fmt"></strong></label>
        <a href="https://scryfall.com/docs/syntax" target="_blank" rel="noopener">Search syntax help</a>
      </div>
      <p id="active-hint" class="hint"></p>
    </section>
    <p id="status" class="muted"></p>
    <section id="results" class="grid"></section>
    <div class="center"><button id="more" class="secondary" hidden>Load more</button></div>`;

  const $ = (sel) => root.querySelector(sel);

  function refreshChrome() {
    const a = state.active;
    $("#legal-wrap").hidden = !a?.format;
    if (a?.format) $("#legal-fmt").textContent = formatName(a.format);
    $("#active-hint").innerHTML = a
      ? `Adding to <a href="#/c/${a.id}">${esc(a.name)}</a> (${a.kind}${a.format ? `, ${esc(formatName(a.format))}` : ""}).`
      : `No deck or cube under construction. Pick one in the header, or <a href="#/decks">create a deck</a>, to get + buttons.`;
    renderResults();
  }

  function tile(card) {
    const a = state.active;
    const have = activeCounts(card.oracle_id);
    const buttons = !a
      ? ""
      : a.kind === "deck"
        ? `<button data-add="main" title="Add to main deck">+ Main</button>
           <button data-add="side" class="secondary" title="Add to sideboard">+ Side</button>`
        : `<button data-add="main" title="Add to cube">+ Add</button>`;
    const badge = have.total
      ? `<span class="have full">${have.main}${a?.kind === "deck" && have.side ? ` + ${have.side} SB` : ""} in ${a.kind}</span>`
      : "";
    return `
      <div class="tile" data-oid="${esc(card.oracle_id)}">
        ${card.image ? `<img src="${esc(card.image)}" alt="${esc(card.name)}" loading="lazy" data-details />` : `<div class="noimg" data-details>${esc(card.name)}</div>`}
        <div class="tile-bar">${badge}<span class="spacer"></span>${buttons}</div>
      </div>`;
  }

  function renderResults() {
    $("#results").innerHTML = memory.results.map(tile).join("");
    $("#more").hidden = !memory.hasMore;
    if (memory.results.length) {
      $("#status").textContent = `${memory.total} cards found${memory.hasMore ? `, showing ${memory.results.length}` : ""}.`;
    }
  }

  async function search(page = 1) {
    const q = $("#q").value.trim();
    if (!q) return;
    memory.query = q;
    memory.legalOnly = $("#legal").checked;
    const fmt = state.active?.format;
    const fullQuery = fmt && memory.legalOnly ? `${q} f:${fmt}` : q;
    $("#status").textContent = "Searching...";
    try {
      const data = await api(`/api/cards/search?q=${encodeURIComponent(fullQuery)}&page=${page}`);
      memory.results = page === 1 ? data.cards : memory.results.concat(data.cards);
      memory.page = page;
      memory.hasMore = data.has_more;
      memory.total = data.total_cards;
      renderResults();
    } catch (e) {
      if (page === 1) memory.results = [];
      renderResults();
      $("#status").textContent = e.message;
    }
  }

  async function add(oracleId, board) {
    const a = state.active;
    if (!a) return;
    try {
      const r = await api(`/api/collections/${a.id}/cards`, { method: "POST", body: { oracle_id: oracleId, board } });
      setActive(r.collection);
      toast(`Added ${r.added.name} to ${a.name}${board === "side" ? " (sideboard)" : ""}`);
    } catch (e) {
      toast(e.message, "error");
    }
  }

  $("#search-form").addEventListener("submit", (e) => {
    e.preventDefault();
    search(1);
  });
  $("#legal").addEventListener("change", () => memory.query && search(1));
  $("#more").addEventListener("click", () => search(memory.page + 1));
  $("#results").addEventListener("click", (e) => {
    const tileEl = e.target.closest(".tile");
    if (!tileEl) return;
    const card = memory.results.find((c) => c.oracle_id === tileEl.dataset.oid);
    const btn = e.target.closest("[data-add]");
    if (btn) add(tileEl.dataset.oid, btn.dataset.add);
    else if (e.target.closest("[data-details]") && card) openModal(cardDetailsHtml(card));
  });

  refreshChrome();
  return onActiveChange(refreshChrome);
}
