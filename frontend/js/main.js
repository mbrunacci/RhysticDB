// Entry point: hash router, header (active deck picker), card database banner.
import { api } from "./api.js";
import { onActiveChange, refreshActive, setActive, state } from "./state.js";
import { esc, initGlobalUi, toast } from "./ui.js";
import { renderCollection } from "./views/collection.js";
import { renderLibrary } from "./views/library.js";
import { renderArchetype, renderCard, renderCompare, renderMeta, renderMetaDeck } from "./views/pages.js";
import { renderSearch } from "./views/search.js";

const routes = [
  [/^#\/search$/, (root) => renderSearch(root), "search"],
  [/^#\/decks$/, (root) => renderLibrary(root, "deck"), "decks"],
  [/^#\/cubes$/, (root) => renderLibrary(root, "cube"), "cubes"],
  [/^#\/c\/(\d+)$/, (root, id) => renderCollection(root, Number(id)), null],
  [/^#\/meta(?:\/([a-z]+))?$/, (root, fmt) => renderMeta(root, fmt), "meta"],
  [/^#\/meta\/([a-z]+)\/a\/(\d+)$/, (root, fmt, id) => renderArchetype(root, fmt, Number(id)), "meta"],
  [/^#\/meta\/deck\/(\d+)$/, (root, id) => renderMetaDeck(root, Number(id)), "meta"],
  [/^#\/card\/([0-9a-f-]+)(?:\/([a-z]+))?$/, (root, oid, fmt) => renderCard(root, oid, fmt), null],
  [/^#\/compare(?:\/([^/]+))?(?:\/([^/]+))?$/, (root, a, b) => renderCompare(root, a, b), "decks"],
];

let cleanup = null;

async function route() {
  const hash = location.hash || "#/search";
  if (cleanup) cleanup();
  cleanup = null;
  const root = document.getElementById("view");
  for (const [re, render, nav] of routes) {
    const m = hash.match(re);
    if (!m) continue;
    document.querySelectorAll("[data-nav]").forEach((a) => a.classList.toggle("current", a.dataset.nav === nav));
    root.innerHTML = "";
    cleanup = (await render(root, ...m.slice(1))) || null;
    return;
  }
  location.hash = "#/search";
}

// Header widget: which collection is "under construction" and receives cards from search.
export async function renderActiveWidget() {
  const widget = document.getElementById("active-widget");
  let building = [];
  try {
    building = (await api("/api/collections")).filter((c) => c.under_construction);
  } catch {
    /* header is best effort */
  }
  const active = state.active;
  if (!building.length && !active) {
    widget.innerHTML = `<span class="muted">No deck under construction</span>`;
    return;
  }
  const options = building
    .map((c) => `<option value="${c.id}" ${active?.id === c.id ? "selected" : ""}>${esc(c.name)} (${c.kind})</option>`)
    .join("");
  const counts = active ? `${active.counts.main}${active.kind === "deck" ? ` + ${active.counts.side || 0}` : ""} cards` : "";
  widget.innerHTML = `
    <label>Building
      <select id="active-select">
        <option value="">(none)</option>${options}
      </select>
    </label>
    ${active ? `<a href="#/c/${active.id}">${esc(counts)}</a>` : ""}`;
  widget.querySelector("#active-select").addEventListener("change", async (e) => {
    try {
      setActive(await api("/api/active", { method: "PUT", body: { collection_id: e.target.value ? Number(e.target.value) : null } }));
    } catch (err) {
      toast(err.message, "error");
    }
  });
}

async function renderBanner() {
  const el = document.getElementById("banner");
  try {
    state.cardDb = await api("/api/carddb/status");
  } catch {
    return;
  }
  el.innerHTML = state.cardDb.count
    ? ""
    : `<div class="banner">The local card database is empty, so cards can't be added to decks yet. In <code>backend/</code> run
        <code>uv run rhysticdb bulk download oracle_cards</code> then <code>uv run rhysticdb cards import</code>, and reload.</div>`;
}

async function init() {
  initGlobalUi();
  onActiveChange(() => renderActiveWidget());
  try {
    state.formats = await api("/api/formats");
    await refreshActive();
  } catch (e) {
    toast(`Could not reach the backend: ${e.message}`, "error");
  }
  renderBanner();
  window.addEventListener("hashchange", route);
  route();
}

init();
