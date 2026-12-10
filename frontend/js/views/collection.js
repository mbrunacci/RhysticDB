// Deck / cube viewer and editor.
import { api } from "../api.js";
import { formatOptions, refreshActive, setActive, state } from "../state.js";
import { attachAutocomplete, cardImage, esc, openCardModal, openModal, toast } from "../ui.js";
import { bindStats, statsHtml } from "./charts.js";
import { releaseSuggestions, renderSuggestions, suggestionViewLabel, toggleSuggestionView } from "./suggestions.js";
import { renderTags } from "./tags.js";

const BOARD_LABELS = { main: "Main deck", side: "Sideboard", maybe: "Maybeboard" };
const CUBE_BOARD_LABELS = { main: "Cube", maybe: "Maybeboard" };
const TYPE_ORDER = ["Creature", "Planeswalker", "Battle", "Instant", "Sorcery", "Artifact", "Enchantment", "Land"];
const COLOR_NAMES = { W: "White", U: "Blue", B: "Black", R: "Red", G: "Green" };
const COLOR_ORDER = ["White", "Blue", "Black", "Red", "Green", "Multicolor", "Colorless", "Lands"];

let viewMode = "list"; // "list" or "visual", remembered while the app is open
let tab = "cards"; // "cards", "stats" or "tags"

function typeGroup(card) {
  const front = (card.type_line || "").split(" // ")[0];
  return TYPE_ORDER.find((t) => front.includes(t)) || "Other";
}

function colorGroup(card) {
  const front = (card.type_line || "").split(" // ")[0];
  if (front.includes("Land") && !front.includes("Creature")) return "Lands";
  const colors = card.colors || [];
  if (colors.length > 1) return "Multicolor";
  if (colors.length === 0) return "Colorless";
  return COLOR_NAMES[colors[0]];
}

function groupCards(cards, kind) {
  const by = kind === "cube" ? colorGroup : typeGroup;
  const order = kind === "cube" ? COLOR_ORDER : [...TYPE_ORDER, "Other"];
  const groups = new Map(order.map((g) => [g, []]));
  for (const c of cards) groups.get(by(c)).push(c);
  return [...groups].filter(([, list]) => list.length);
}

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

  function rowHtml(c) {
    const issues = issuesFor(c.oracle_id);
    const flag = issues.length
      ? `<span class="flag ${issues.some((i) => i.level === "error") ? "error" : "warning"}" title="${esc(issues.map((i) => i.message).join("\n"))}">!</span>`
      : "";
    const moveOpts = boards.map((b) => `<option value="${b}" ${b === c.board ? "selected" : ""}>${labels[b]}</option>`).join("");
    return `
      <div class="card-row" data-oid="${esc(c.oracle_id)}" data-board="${c.board}">
        <button class="icon" data-act="dec" title="One less">−</button>
        <span class="qty">${c.quantity}</span>
        <button class="icon" data-act="inc" title="One more">+</button>
        <a class="card-name" data-act="details" data-preview="${esc(c.image_normal || "")}">${esc(c.name)}</a>
        ${flag}
        <span class="mana">${esc(c.mana_cost)}</span>
        <select data-act="move" title="Move to another board">${moveOpts}</select>
        <button class="icon danger" data-act="remove" title="Remove">×</button>
      </div>`;
  }

  function tileHtml(c) {
    return `
      <div class="tile" data-oid="${esc(c.oracle_id)}" data-board="${c.board}">
        ${cardImage(c, `data-act="details"`)}
        <div class="tile-bar">
          <span class="have">${c.quantity}x</span><span class="spacer"></span>
          <button class="icon" data-act="dec" title="One less">−</button>
          <button class="icon" data-act="inc" title="One more">+</button>
          <button class="icon danger" data-act="remove" title="Remove">×</button>
        </div>
      </div>`;
  }

  function boardHtml(board) {
    const cards = d.cards.filter((c) => c.board === board);
    if (!cards.length && board !== "main") return "";
    const groups = groupCards(cards, d.kind)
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
    const countText = boards.map((b) => `${labels[b]} ${d.counts[b] || 0}`).join(" · ");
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
        ${[["cards", "Cards"], ["stats", "Mana curve"], ["tags", "Tags"], ["suggest", "Suggestions"]]
          .map(([k, label]) => `<button role="tab" data-tab="${k}" class="${tab === k ? "current" : ""}">${label}</button>`)
          .join("")}
      </div>
      ${tab === "stats" ? statsHtml(d.stats) : ""}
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
        <input id="add-name" list="add-sugg" placeholder="Add a card by name" autocomplete="off" />
        <datalist id="add-sugg"></datalist>
        <input id="add-qty" type="number" min="1" max="100" value="1" title="Copies" />
        <select id="add-board">${boards.map((b) => `<option value="${b}">${labels[b]}</option>`).join("")}</select>
        <button>Add</button>
        <a href="#/search" id="to-search">or browse Search</a>
      </form>
      ${boards.map(boardHtml).join("")}`;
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
    if (tab === "stats") bindStats(root, d.stats);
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

    attachAutocomplete($("#add-name"), $("#add-sugg"), async (q) =>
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
      section.addEventListener("change", onCardAction);
    });
  }

  async function onCardAction(e) {
    const el = e.target.closest("[data-act]");
    const holder = e.target.closest("[data-oid]");
    if (!el || !holder) return;
    const act = el.dataset.act;
    if (act === "move" && e.type !== "change") return;
    if (act !== "move" && e.type === "change") return;
    const { oid, board } = holder.dataset;
    const card = d.cards.find((c) => c.oracle_id === oid && c.board === board);
    const url = `/api/collections/${d.id}/cards/${board}/${encodeURIComponent(oid)}`;
    if (act === "details") return openCardModal(card);
    if (act === "inc") {
      // Goes through "add" so the format check applies.
      return call(api(`/api/collections/${d.id}/cards`, { method: "POST", body: { oracle_id: oid, board, quantity: 1 } }));
    }
    if (act === "dec") return call(api(url, { method: "PATCH", body: { quantity: card.quantity - 1 } }));
    if (act === "remove") return call(api(url, { method: "DELETE" }));
    if (act === "move") return call(api(url, { method: "PATCH", body: { new_board: el.value } }));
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
