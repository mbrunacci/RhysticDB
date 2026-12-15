// Deck / cube viewer and editor.
import { api } from "../api.js";
import { formatOptions, refreshActive, setActive, state } from "../state.js";
import { attachAutocomplete, cardImage, closeModal, CURRENCIES, esc, formatPrice, manaCost, openCardModal, openModal, toast } from "../ui.js";
import { bindStats, statsHtml } from "./charts.js";
import { renderHand } from "./hand.js";
import { releaseSuggestions, renderSuggestions, suggestionViewLabel, toggleSuggestionView } from "./suggestions.js";
import { renderTags } from "./tags.js";

const BOARD_LABELS = { main: "Main deck", side: "Sideboard", maybe: "Maybeboard" };
const CUBE_BOARD_LABELS = { main: "Cube", maybe: "Maybeboard" };
// Two stacked cards: the button that opens a row's "move to board" menu.
const BOARD_ICON = `<svg viewBox="0 0 16 16" width="14" height="14" aria-hidden="true"><rect x="5" y="1.5" width="8" height="11" rx="1.5" fill="none" stroke="currentColor" stroke-width="1.3"/><rect x="2.5" y="4" width="8" height="10.5" rx="1.5" fill="var(--panel)" stroke="currentColor" stroke-width="1.3"/></svg>`;

// Close any open board menu when clicking elsewhere (registered once for the whole app).
document.addEventListener("click", (e) => {
  document.querySelectorAll(".board-menu:not([hidden])").forEach((m) => {
    if (!m.parentElement.contains(e.target)) m.hidden = true;
  });
});
const TYPE_ORDER = ["Creature", "Planeswalker", "Battle", "Instant", "Sorcery", "Artifact", "Enchantment", "Land"];
const COLOR_NAMES = { W: "White", U: "Blue", B: "Black", R: "Red", G: "Green" };
const COLOR_ORDER = ["White", "Blue", "Black", "Red", "Green", "Multicolor", "Colorless", "Lands"];

let viewMode = "list"; // "list" or "visual", remembered while the app is open
let tab = "cards"; // "cards", "stats", "hand", "tags" or "suggest"

const front = (card) => (card.type_line || "").split(" // ")[0];
const isLand = (card) => front(card).includes("Land") && !front(card).includes("Creature");
const UNTAGGED = "Untagged";
const MV_ORDER = ["0", "1", "2", "3", "4", "5", "6", "7+", "Lands"];

// Ways to group the card list: how to name a card's group, and the order of the groups.
const GROUPINGS = {
  type: { label: "Card type", of: (c) => TYPE_ORDER.find((t) => front(c).includes(t)) || "Other", order: () => [...TYPE_ORDER, "Other"] },
  mv: { label: "Mana value", of: (c) => (isLand(c) ? "Lands" : MV_ORDER[Math.min(Math.floor(c.cmc || 0), 7)]), order: () => MV_ORDER },
  color: {
    label: "Colour",
    of: (c) => (isLand(c) ? "Lands" : (c.colors || []).length > 1 ? "Multicolor" : (c.colors || []).length ? COLOR_NAMES[c.colors[0]] : "Colorless"),
    order: () => COLOR_ORDER,
  },
  tag: {
    label: "Custom tag",
    of: (c) => c.tag || UNTAGGED,
    order: (cards) => [...[...new Set(cards.map((c) => c.tag).filter(Boolean))].sort((a, b) => a.localeCompare(b)), UNTAGGED],
  },
};
const SORTS = {
  name: { label: "Name", cmp: (a, b) => a.name.localeCompare(b.name) },
  mv: { label: "Mana value", cmp: (a, b) => (a.cmc || 0) - (b.cmc || 0) || a.name.localeCompare(b.name) },
};

// Group and sort choices, remembered per kind (deck or cube) in this browser.
function listPrefs(kind) {
  const saved = JSON.parse(localStorage.getItem(`list-prefs-${kind}`) || "{}");
  return {
    group: GROUPINGS[saved.group] ? saved.group : kind === "cube" ? "color" : "type",
    sort: SORTS[saved.sort] ? saved.sort : "mv",
    price: saved.price === "off" || CURRENCIES[saved.price] ? saved.price : "usd", // needs the printings data
  };
}
const saveListPrefs = (kind, prefs) => localStorage.setItem(`list-prefs-${kind}`, JSON.stringify(prefs));

function groupCards(cards, prefs) {
  const g = GROUPINGS[prefs.group];
  const groups = new Map(g.order(cards).map((name) => [name, []]));
  for (const c of cards) groups.get(g.of(c))?.push(c);
  return [...groups].filter(([, list]) => list.length).map(([name, list]) => [name, list.sort(SORTS[prefs.sort].cmp)]);
}

const tagChip = (c) =>
  `<button class="tag-chip ${c.tag ? "" : "empty"}" data-act="tag" title="${c.tag ? "Change or remove the custom tag" : "Give this card a custom tag, to group the deck by"}">${c.tag ? esc(c.tag) : "+ tag"}</button>`;

function reportHtml(r) {
  if (!r) return "";
  const parts = [`<strong>Imported ${r.added} card${r.added === 1 ? "" : "s"}.</strong>`];
  if (r.unresolved.length) {
    parts.push(`<p>Couldn't find these cards:</p><ul>${r.unresolved
      .map((u) => `<li>line ${u.line}: ${esc(u.name)}${u.suggestions.length ? ` (did you mean ${u.suggestions.map(esc).join(", ")}?)` : ""}</li>`)
      .join("")}</ul>`);
  }
  if (r.rejected.length) {
    parts.push(`<p>Skipped because of the format:</p><ul>${r.rejected.map((x) => `<li>${esc(x.reason)}</li>`).join("")}</ul>`);
  }
  if (r.unparsed.length) {
    parts.push(`<p>Couldn't read these lines:</p><ul>${r.unparsed.map((x) => `<li>line ${x.line}: ${esc(x.text)}</li>`).join("")}</ul>`);
  }
  const clean = !r.unresolved.length && !r.rejected.length && !r.unparsed.length;
  return `<div class="report ${clean ? "ok" : "warn"}"><button class="icon dismiss" title="Dismiss">×</button>${parts.join("")}</div>`;
}

export async function renderCollection(root, id) {
  let d;
  try {
    d = await api(`/api/collections/${id}`);
  } catch (e) {
    root.innerHTML = `<p class="error">${esc(e.message)}</p><p><a href="#/decks">Back to decks</a></p>`;
    return;
  }
  let report = state.pendingReport;
  state.pendingReport = null;
  const boards = d.kind === "deck" ? ["main", "side", "maybe"] : ["main", "maybe"];
  const labels = d.kind === "deck" ? BOARD_LABELS : CUBE_BOARD_LABELS;

  // Apply a fresh collection detail from the server and keep the header in sync.
  async function apply(detail, { metaChanged = false } = {}) {
    d = detail;
    if (d.active) setActive(d);
    else if (state.active?.id === d.id || metaChanged) await refreshActive();
    render();
  }

  async function call(promise, opts) {
    try {
      const result = await promise;
      await apply(result.collection || result, opts);
      return result;
    } catch (e) {
      toast(e.message, "error");
    }
  }

  const patchMeta = (body) => call(api(`/api/collections/${d.id}`, { method: "PATCH", body }), { metaChanged: true });

  function issuesFor(oid) {
    return d.issues.filter((i) => i.oracle_id === oid);
  }

  // Prices (only with the printings data): one copy's price in rows, the deck total up top.
  const currency = () => (d.printings ? listPrefs(d.kind).price : "off");
  function priceHtml(c) {
    const cur = currency();
    if (cur === "off") return "";
    const v = c.prices?.[cur];
    const how = c.printing ? `${c.printing.set_code} printing` : "cheapest printing";
    return `<span class="price muted small" title="One copy, ${how}">${v == null ? "–" : formatPrice(v, cur)}</span>`;
  }
  function totalPriceHtml() {
    const cur = currency();
    if (cur === "off" || !d.prices) return "";
    const missing = d.prices[`${cur}_missing`];
    const when = d.prices.updated_at ? ` Prices from ${d.prices.updated_at.slice(0, 10)}.` : "";
    const what = d.kind === "deck" ? "Main deck and sideboard" : "The cube";
    const tip = `${what}: chosen printings, else the cheapest printing of each card.${missing ? ` ${missing} cop${missing === 1 ? "y has" : "ies have"} no price.` : ""}${when}`;
    return ` · <span class="deck-price" title="${esc(tip)}">${formatPrice(d.prices[cur], cur)}${missing ? "+" : ""}</span>`;
  }
  const printingLabel = (c) => (c.printing ? `${c.printing.set_name} (${c.printing.set_code} ${c.printing.collector_number})` : "");

  function rowHtml(c) {
    const issues = issuesFor(c.oracle_id);
    const flag = issues.length
      ? `<span class="flag ${issues.some((i) => i.level === "error") ? "error" : "warning"}" title="${esc(issues.map((i) => i.message).join("\n"))}">!</span>`
      : "";
    const moveOpts = boards
      .map((b) => `<button type="button" data-act="move" data-to="${b}" class="${b === c.board ? "on" : ""}" role="menuitem">${labels[b]}</button>`)
      .join("");
    return `
      <div class="card-row" data-oid="${esc(c.oracle_id)}" data-board="${c.board}">
        <button class="icon" data-act="dec" title="One less">−</button>
        <span class="qty">${c.quantity}</span>
        <button class="icon" data-act="inc" title="One more">+</button>
        <a class="card-name" data-act="details" data-preview="${esc(c.image_normal || "")}" title="${esc(printingLabel(c))}">${esc(c.name)}</a>
        ${flag}
        ${tagChip(c)}
        <span class="mana">${manaCost(c.mana_cost)}</span>
        ${priceHtml(c)}
        <span class="board-pick">
          <button type="button" class="icon board-btn" data-act="board-menu" title="${labels[c.board]}: click to move to another board" aria-haspopup="menu">${BOARD_ICON}<span class="caret">▾</span></button>
          <span class="board-menu" role="menu" hidden>${moveOpts}</span>
        </span>
        <button class="icon danger" data-act="remove" title="Remove">×</button>
      </div>`;
  }

  function tileHtml(c) {
    return `
      <div class="tile" data-oid="${esc(c.oracle_id)}" data-board="${c.board}">
        ${cardImage(c, `data-act="details"`)}
        <div class="tile-bar">
          <span class="have">${c.quantity}x</span><span class="tile-tag">${tagChip(c)}${priceHtml(c)}</span><span class="spacer"></span>
          <button class="icon" data-act="dec" title="One less">−</button>
          <button class="icon" data-act="inc" title="One more">+</button>
          <button class="icon danger" data-act="remove" title="Remove">×</button>
        </div>
      </div>`;
  }

  function boardHtml(board) {
    const cards = d.cards.filter((c) => c.board === board);
    if (!cards.length && board !== "main") return "";
    const groups = groupCards(cards, listPrefs(d.kind))
      .map(([name, list]) => {
        const n = list.reduce((s, c) => s + c.quantity, 0);
        const body = viewMode === "list" ? `<div class="rows">${list.map(rowHtml).join("")}</div>` : `<div class="grid small-grid">${list.map(tileHtml).join("")}</div>`;
        return `<div class="group"><h4>${name} (${n})</h4>${body}</div>`;
      })
      .join("");
    return `
      <section class="board">
        <h3>${labels[board]} (${d.counts[board] || 0})</h3>
        ${cards.length ? `<div class="${viewMode === "list" ? "columns" : ""}">${groups}</div>` : `<p class="muted">Empty. Add cards below, paste a list, or use Search.</p>`}
      </section>`;
  }

  // Under construction or not, and whether Search adds cards here.
  function statusHtml() {
    if (!d.under_construction) return `<button data-build="start" class="secondary" title="Put it in the Building menu, so Search adds cards here">Start building</button>`;
    return `<span class="badge uc">Under construction <button data-build="stop" title="Remove from the Building menu (keeps the ${d.kind})" aria-label="No longer under construction">×</button></span>
      ${d.active ? `<span class="badge active" title="Search adds cards here">Active</span>` : `<button data-build="activate" class="secondary" title="Search will add cards here">Make active</button>`}`;
  }

  function render() {
    const countText = boards.map((b) => `${labels[b]} ${d.counts[b] || 0}`).join(" · ") + totalPriceHtml();
    root.innerHTML = `
      <div class="title-row">
        <input id="name" class="title-input" value="${esc(d.name)}" maxlength="200" title="Click to rename" />
        <span class="badge">${d.kind}</span>
        <span id="build-status" class="build-status">${statusHtml()}</span>
      </div>
      <div class="row toolbar">
        <label>Format <select id="format">${formatOptions(d.format)}</select></label>
        <span class="spacer"></span>
        <button id="toggle-view" class="secondary">${tab === "suggest" ? suggestionViewLabel() : viewMode === "list" ? "Show images" : "Show list"}</button>
        <button id="toggle-paste" class="secondary">Paste list</button>
        <button id="export" class="secondary">Export</button>
        ${d.kind === "deck" ? `<a class="button secondary" href="#/compare/c:${d.id}">Compare</a>` : ""}
        <button id="duplicate" class="secondary" title="Make a copy with all cards">Duplicate</button>
        <button id="delete" class="danger">Delete</button>
      </div>
      <p class="muted">${countText}</p>
      <details class="notes" ${d.description ? "open" : ""}>
        <summary>Notes${d.description ? "" : " (none yet)"}</summary>
        <textarea id="notes" maxlength="20000" placeholder="Plans, sideboard guide, cards to try, where the list came from...">${esc(d.description || "")}</textarea>
        <span class="saved" id="notes-saved"></span>
      </details>
      <form id="paste" class="panel" hidden>
        <textarea rows="10" placeholder="Paste a list: one card per line, e.g. 4 Lightning Bolt"></textarea>
        <div class="row">
          <label><input type="checkbox" id="replace" /> Replace all current cards</label>
          <span class="spacer"></span>
          <button>Import</button>
        </div>
      </form>
      <div class="tabs" role="tablist">
        ${[["cards", "Cards"], ["stats", "Mana curve"], ...(d.kind === "deck" ? [["hand", "Sample hand"]] : []), ["tags", "Tags"], ["suggest", "Suggestions"]]
          .map(([k, label]) => `<button role="tab" data-tab="${k}" class="${tab === k ? "current" : ""}">${label}</button>`)
          .join("")}
      </div>
      ${tab === "stats" ? statsHtml(d) : ""}
      ${tab === "hand" ? `<div id="hand-panel"></div>` : ""}
      ${tab === "tags" ? `<div id="tags-panel"></div>` : ""}
      ${tab === "suggest" ? `<div id="suggest-panel"></div>` : ""}
      ${tab === "cards" ? cardsTabHtml() : ""}`;
    bind();
  }

  function cardsTabHtml() {
    return `
      <div id="report">${reportHtml(report)}</div>
      ${d.issues.length ? `<ul class="issues">${d.issues.map((i) => `<li class="${i.level}">${esc(i.message)}</li>`).join("")}</ul>` : ""}
      <form id="add" class="row panel">
        <input id="add-name" placeholder="Add a card by name (Tab completes)" />
        <input id="add-qty" type="number" min="1" max="100" value="1" title="Copies" />
        <select id="add-board">${boards.map((b) => `<option value="${b}">${labels[b]}</option>`).join("")}</select>
        <button>Add</button>
        <a href="#/search" id="to-search">or browse Search</a>
      </form>
      ${listOptionsHtml()}
      ${boards.map(boardHtml).join("")}`;
  }

  function listOptionsHtml() {
    const prefs = listPrefs(d.kind);
    const opts = (all, cur) => Object.entries(all).map(([k, v]) => `<option value="${k}" ${k === cur ? "selected" : ""}>${v.label}</option>`).join("");
    return `<div class="row list-options small">
        <label>Group by <select id="group-by">${opts(GROUPINGS, prefs.group)}</select></label>
        <label>Sort by <select id="sort-by">${opts(SORTS, prefs.sort)}</select></label>
        ${d.printings ? `<label>Prices <select id="price-in">${opts({ off: { label: "Hide" }, ...Object.fromEntries(Object.entries(CURRENCIES).map(([k, v]) => [k, { label: v }])) }, prefs.price)}</select></label>` : ""}
      </div>`;
  }

  // Card details from a deck: the usual popup plus which printing the deck uses.
  function openDetails(card) {
    openCardModal(card);
    if (!d.printings) return;
    const p = card.printing;
    const current = p ? `${esc(p.set_name)} (${esc(p.set_code)} ${esc(p.collector_number)})` : "Default picture; prices use the cheapest printing";
    document.getElementById("modal-tags")?.insertAdjacentHTML(
      "beforebegin",
      `<div class="printing-box"><h4>Printing in this ${d.kind}</h4>
        <p class="small">${current} <button type="button" id="choose-printing" class="secondary">Choose printing${card.printing_count ? ` (${card.printing_count})` : ""}</button></p></div>`,
    );
    document.getElementById("choose-printing").addEventListener("click", () => openPrintingPicker(card));
  }

  // Every printing of a card as pictures; clicking one makes the deck use it.
  async function openPrintingPicker(card) {
    const url = `/api/collections/${d.id}/cards/${card.board}/${encodeURIComponent(card.oracle_id)}`;
    openModal(`<h2>Printings of ${esc(card.name)}</h2><p class="muted">Loading...</p>`);
    const found = await api(`/api/cards/local/${encodeURIComponent(card.oracle_id)}/printings`);
    const cur = currency() === "off" ? "usd" : currency();
    const chosenId = card.printing?.id || "";
    const tile = (p) => `
      <button type="button" class="printing ${p.id === chosenId ? "on" : ""}" data-printing="${esc(p.id)}" title="${esc(`${p.set_name}, ${p.artist || "unknown artist"}`)}">
        ${p.image_normal ? `<img src="${esc(p.image_normal)}" alt="${esc(p.set_name)}" loading="lazy" />` : `<span class="noimg">${esc(p.set_name)}</span>`}
        <span class="small"><strong>${esc(p.set_code)}</strong> ${esc(p.collector_number)} · ${esc((p.released_at || "").slice(0, 4))}${p.finishes.includes("nonfoil") ? "" : " · foil"}</span>
        <span class="small muted">${formatPrice(p.prices[cur], cur) || "no price"}</span>
      </button>`;
    openModal(`
      <h2>Printings of ${esc(card.name)}</h2>
      <p class="muted small">${found.length} paper printing${found.length === 1 ? "" : "s"}, newest first. Prices are the cheapest finish of each printing. The deck only changes its picture, price and the set code in exports.</p>
      <p><button type="button" class="secondary ${chosenId ? "" : "on"}" data-printing="">Use the default picture (cheapest price)</button></p>
      <div class="printing-grid">${found.map(tile).join("")}</div>`);
    document.querySelectorAll("#modal-body [data-printing]").forEach((b) =>
      b.addEventListener("click", async () => {
        const result = await call(api(url, { method: "PATCH", body: { printing_id: b.dataset.printing } }));
        if (result !== undefined) {
          closeModal();
          toast(b.dataset.printing ? "Printing chosen" : "Back to the default printing");
        }
      }),
    );
  }

  // A small popup to set, change or remove a card's custom tag, with the deck's tags to pick from.
  function openTagEditor(card) {
    const url = `/api/collections/${d.id}/cards/${card.board}/${encodeURIComponent(card.oracle_id)}`;
    const used = [...new Set(d.cards.map((c) => c.tag).filter(Boolean))].sort((a, b) => a.localeCompare(b));
    openModal(`
      <h2>Custom tag for ${esc(card.name)}</h2>
      <p class="muted small">Your own label (for example "Removal" or "Win conditions"). Group the list by "Custom tag" to see the deck in these groups.</p>
      <form id="tag-form" class="row">
        <input id="tag-input" maxlength="40" value="${esc(card.tag || "")}" placeholder="Tag name" autocomplete="off" />
        <button>Save</button>
        ${card.tag ? `<button type="button" id="tag-clear" class="secondary">Remove tag</button>` : ""}
      </form>
      ${used.length ? `<p class="small">Tags in this ${d.kind}: ${used.map((t) => `<button type="button" class="tag-chip" data-pick="${esc(t)}">${esc(t)}</button>`).join(" ")}</p>` : ""}`);
    const save = async (tag) => {
      closeModal();
      await call(api(url, { method: "PATCH", body: { tag } }));
    };
    const input = document.getElementById("tag-input");
    input.focus();
    input.select();
    document.getElementById("tag-form").addEventListener("submit", (e) => {
      e.preventDefault();
      save(input.value.trim());
    });
    document.getElementById("tag-clear")?.addEventListener("click", () => save(""));
    document.querySelectorAll("#modal-body [data-pick]").forEach((b) => b.addEventListener("click", () => save(b.dataset.pick)));
  }

  function bind() {
    const $ = (sel) => root.querySelector(sel);

    $("#name").addEventListener("change", (e) => e.target.value.trim() && patchMeta({ name: e.target.value.trim() }));
    $("#format").addEventListener("change", (e) => patchMeta({ format: e.target.value || null }));
    $("#build-status").addEventListener("click", (e) => {
      const act = e.target.closest("[data-build]")?.dataset.build;
      if (act === "activate") call(api("/api/active", { method: "PUT", body: { collection_id: d.id } }), { metaChanged: true });
      else if (act) patchMeta({ under_construction: act === "start" });
    });
    // Notes save as you type (after a pause) without redrawing the page, so the cursor stays put.
    let notesTimer;
    $("#notes").addEventListener("input", (e) => {
      clearTimeout(notesTimer);
      $("#notes-saved").textContent = "";
      notesTimer = setTimeout(async () => {
        try {
          await api(`/api/collections/${d.id}`, { method: "PATCH", body: { description: e.target.value } });
          d.description = e.target.value;
          const saved = root.querySelector("#notes-saved");
          if (saved) saved.textContent = "Saved";
        } catch (err) {
          toast(err.message, "error");
        }
      }, 700);
    });
    $("#toggle-view").addEventListener("click", () => {
      if (tab === "suggest") {
        toggleSuggestionView(); // the Suggestions tab has its own list / images setting
        render();
        return;
      }
      viewMode = viewMode === "list" ? "visual" : "list";
      tab = "cards";
      render();
    });
    $("#toggle-paste").addEventListener("click", () => {
      $("#paste").hidden = !$("#paste").hidden;
      if (!$("#paste").hidden) $("#paste textarea").focus();
    });
    root.querySelectorAll("[data-tab]").forEach((b) =>
      b.addEventListener("click", () => {
        if (b.dataset.tab !== tab) releaseSuggestions(d.id);
        tab = b.dataset.tab;
        render();
      }),
    );
    if (tab === "stats") bindStats(root, d, render);
    if (tab === "hand") renderHand($("#hand-panel"), d);
    if (tab === "tags") renderTags($("#tags-panel"), d);
    if (tab === "suggest") renderSuggestions($("#suggest-panel"), d, (detail) => apply(detail));

    $("#duplicate").addEventListener("click", async () => {
      const name = prompt("Name for the copy:", `${d.name} (copy)`);
      if (name === null) return;
      try {
        const copy = await api(`/api/collections/${d.id}/duplicate`, { method: "POST", body: { name } });
        toast(`Created ${copy.name}`);
        location.hash = `#/c/${copy.id}`;
      } catch (e) {
        toast(e.message, "error");
      }
    });

    $("#report .dismiss")?.addEventListener("click", () => {
      report = null;
      $("#report").innerHTML = "";
    });

    $("#paste").addEventListener("submit", async (e) => {
      e.preventDefault();
      const text = $("#paste textarea").value;
      if (!text.trim()) return;
      const replace = $("#replace").checked;
      if (replace && !confirm("Replace all cards currently in this list?")) return;
      const result = await call(api(`/api/collections/${d.id}/import`, { method: "POST", body: { text, replace } }));
      if (result) {
        report = result.report;
        tab = "cards";
        render();
      }
    });

    $("#export").addEventListener("click", async () => {
      try {
        const text = await api(`/api/collections/${d.id}/export`);
        openModal(`
          <h2>Export ${esc(d.name)}</h2>
          <textarea id="export-text" rows="18" readonly>${esc(text)}</textarea>
          <div class="row"><button id="copy-export">Copy to clipboard</button></div>`);
        document.getElementById("copy-export").addEventListener("click", async () => {
          await navigator.clipboard.writeText(text);
          toast("Copied");
        });
      } catch (e) {
        toast(e.message, "error");
      }
    });

    $("#delete").addEventListener("click", async () => {
      if (!confirm(`Delete "${d.name}"? This cannot be undone.`)) return;
      try {
        await api(`/api/collections/${d.id}`, { method: "DELETE" });
        await refreshActive();
        toast(`Deleted ${d.name}`);
        location.hash = d.kind === "deck" ? "#/decks" : "#/cubes";
      } catch (e) {
        toast(e.message, "error");
      }
    });

    if (tab !== "cards") return; // the rest only exists on the Cards tab

    $("#group-by").addEventListener("change", (e) => {
      saveListPrefs(d.kind, { ...listPrefs(d.kind), group: e.target.value });
      render();
    });
    $("#price-in")?.addEventListener("change", (e) => {
      saveListPrefs(d.kind, { ...listPrefs(d.kind), price: e.target.value });
      render();
    });
    $("#sort-by").addEventListener("change", (e) => {
      saveListPrefs(d.kind, { ...listPrefs(d.kind), sort: e.target.value });
      render();
    });
    attachAutocomplete($("#add-name"), async (q) =>
      (await api(`/api/cards/local/autocomplete?q=${encodeURIComponent(q)}`)).map((c) => c.name),
    );
    $("#add").addEventListener("submit", async (e) => {
      e.preventDefault();
      const name = $("#add-name").value.trim();
      if (!name) return;
      const body = { name, quantity: Number($("#add-qty").value) || 1, board: $("#add-board").value };
      const result = await call(api(`/api/collections/${d.id}/cards`, { method: "POST", body }));
      if (result) {
        toast(`Added ${result.added.name}`);
        root.querySelector("#add-name").focus();
      }
    });

    // Card rows and tiles (event delegation).
    root.querySelectorAll(".board").forEach((section) => {
      section.addEventListener("click", onCardAction);
    });
  }

  async function onCardAction(e) {
    const el = e.target.closest("[data-act]");
    const holder = e.target.closest("[data-oid]");
    if (!el || !holder) return;
    const act = el.dataset.act;
    if (act === "board-menu") {
      const menu = el.nextElementSibling;
      document.querySelectorAll(".board-menu").forEach((m) => m !== menu && (m.hidden = true));
      menu.hidden = !menu.hidden;
      return;
    }
    const { oid, board } = holder.dataset;
    const card = d.cards.find((c) => c.oracle_id === oid && c.board === board);
    const url = `/api/collections/${d.id}/cards/${board}/${encodeURIComponent(oid)}`;
    if (act === "details") return openDetails(card);
    if (act === "tag") return openTagEditor(card);
    if (act === "inc") {
      // Goes through "add" so the format check applies.
      return call(api(`/api/collections/${d.id}/cards`, { method: "POST", body: { oracle_id: oid, board, quantity: 1 } }));
    }
    if (act === "dec") return call(api(url, { method: "PATCH", body: { quantity: card.quantity - 1 } }));
    if (act === "remove") return call(api(url, { method: "DELETE" }));
    if (act === "move") {
      el.parentElement.hidden = true;
      if (el.dataset.to === board) return;
      return call(api(url, { method: "PATCH", body: { new_board: el.dataset.to } }));
    }
  }

  // The header's Building menu changed something: redraw just the status, so notes being typed
  // and loaded suggestions stay as they are.
  async function onBuildingChanged() {
    try {
      const { under_construction, active } = await api(`/api/collections/${d.id}`);
      d = { ...d, under_construction, active };
      const box = root.querySelector("#build-status");
      if (box) box.innerHTML = statusHtml();
    } catch {
      /* the page still works, its status is just old */
    }
  }
  window.addEventListener("building-changed", onBuildingChanged);

  render();
  return () => window.removeEventListener("building-changed", onBuildingChanged);
}
