// Entry point: hash router, header (active deck picker), card database banner.
import { api } from "./api.js";
import { onActiveChange, refreshActive, setActive, state } from "./state.js";
import { esc, initGlobalUi, loadIcons, toast } from "./ui.js";
import { renderCollection } from "./views/collection.js";
import { renderDownloads } from "./views/downloads.js";
import { renderLibrary } from "./views/library.js";
import { renderArchetype, renderCard, renderCompare, renderMeta, renderMetaDeck } from "./views/pages.js";
import { renderSettings } from "./views/settings.js";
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
  [/^#\/downloads$/, (root) => renderDownloads(root), "downloads"],
  [/^#\/settings$/, (root) => renderSettings(root), "settings"],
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
  const counts = active ? `${active.counts.main}${active.kind === "deck" ? ` + ${active.counts.side || 0}` : ""} cards` : "";
  const open = widget.querySelector("details")?.open; // stay open while removing several
  const rows = building
    .map(
      (c) => `<li class="${active?.id === c.id ? "current" : ""}">
        <button class="pick" data-pick="${c.id}" title="Search adds cards here">${esc(c.name)} <span class="muted small">${c.kind}</span></button>
        <button class="icon" data-done="${c.id}" data-name="${esc(c.name)}" title="Remove from Building (keeps the ${c.kind})" aria-label="Remove ${esc(c.name)} from Building">×</button></li>`,
    )
    .join("");
  widget.innerHTML = `
    <span>Building</span>
    <details class="build-menu" ${open ? "open" : ""}>
      <summary>${active ? esc(active.name) : `<span class="muted">none selected</span>`}</summary>
      <ul>${rows}${active ? `<li><button class="pick muted" data-pick="">None (keep these, add to nothing)</button></li>` : ""}</ul>
    </details>
    ${active ? `<a href="#/c/${active.id}">${esc(counts)}</a>` : ""}`;
}

// The Building menu: pick where Search adds cards, or take a deck off the list.
function bindBuildMenu() {
  const widget = document.getElementById("active-widget");
  widget.addEventListener("click", async (e) => {
    const btn = e.target.closest("button");
    if (!btn) return;
    try {
      if (btn.dataset.done) {
        await api(`/api/collections/${btn.dataset.done}`, { method: "PATCH", body: { under_construction: false } });
        await refreshActive();
        toast(`${btn.dataset.name} is no longer under construction`);
      } else {
        widget.querySelector("details").open = false;
        const id = btn.dataset.pick ? Number(btn.dataset.pick) : null;
        setActive(await api("/api/active", { method: "PUT", body: { collection_id: id } }));
      }
      // Open pages that show the status update themselves.
      window.dispatchEvent(new CustomEvent("building-changed"));
    } catch (err) {
      toast(err.message, "error");
    }
  });
  document.addEventListener("click", (e) => {
    const menu = widget.querySelector("details[open]");
    // isConnected: removing a deck redraws the menu, which must not count as a click outside
    if (menu && e.target.isConnected && !widget.contains(e.target)) menu.open = false;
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
    : `<div class="banner">The local card database is empty, so cards can't be added to decks yet.
        Get the cards on the <a href="#/downloads">Downloads page</a>.</div>`;
}

async function init() {
  initGlobalUi();
  bindBuildMenu();
  onActiveChange(() => renderActiveWidget());
  try {
    [state.formats] = await Promise.all([api("/api/formats"), loadIcons(() => api("/api/icons"))]);
    await refreshActive();
  } catch (e) {
    toast(`Could not reach the backend: ${e.message}`, "error");
  }
  renderBanner();
  window.addEventListener("data-changed", renderBanner);
  window.addEventListener("hashchange", route);
  route();
}

init();
