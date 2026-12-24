// The printing picker: every printing of a card as pictures. Used by decks (for one card) and by
// the Settings page (for the default basic lands).
import { api } from "../api.js";
import { closeModal, esc, formatPrice, openModal } from "../ui.js";

const SHOWN = 120; // basic lands have over 800 printings: show them in portions
const FILTER_FROM = 30; // a filter box is only useful for long lists

/** `card`: {oracle_id, name}. `onPick(id)` gets "" for the default; the popup closes unless it
 * returns false. */
export async function openPrintings({ card, chosenId = "", currency = "usd", note = "", defaultLabel, onPick }) {
  openModal(`<h2>Printings of ${esc(card.name)}</h2><p class="muted">Loading...</p>`);
  let found;
  try {
    found = await api(`/api/cards/local/${encodeURIComponent(card.oracle_id)}/printings`);
  } catch (e) {
    openModal(`<h2>Printings of ${esc(card.name)}</h2><p class="error">${esc(e.message)}</p>`);
    return;
  }
  const tile = (p) => `
    <button type="button" class="printing ${p.id === chosenId ? "on" : ""}" data-printing="${esc(p.id)}" title="${esc(`${p.set_name}, ${p.artist || "unknown artist"}`)}">
      ${p.image_normal ? `<img src="${esc(p.image_normal)}" alt="${esc(p.set_name)}" loading="lazy" />` : `<span class="noimg">${esc(p.set_name)}</span>`}
      <span class="small"><strong>${esc(p.set_code)}</strong> ${esc(p.collector_number)} · ${esc((p.released_at || "").slice(0, 4))}${p.finishes.includes("nonfoil") ? "" : " · foil"}</span>
      <span class="small muted">${formatPrice(p.prices[currency], currency) || "no price"}</span>
    </button>`;
  openModal(`
    <h2>Printings of ${esc(card.name)}</h2>
    <p class="muted small">${found.length} paper printing${found.length === 1 ? "" : "s"}, newest first. Prices are the cheapest finish of each printing. ${note}</p>
    <div class="row"><button type="button" class="secondary ${chosenId ? "" : "on"}" data-printing="">${esc(defaultLabel)}</button>
      ${found.length >= FILTER_FROM ? `<input id="printing-filter" placeholder="Filter by set, year or artist" autocomplete="off" />` : ""}</div>
    <div class="printing-grid"></div>`);
  const body = document.getElementById("modal-body");
  const grid = body.querySelector(".printing-grid");
  const text = (p) => `${p.set_code} ${p.set_name} ${p.collector_number} ${(p.released_at || "").slice(0, 4)} ${p.artist || ""}`.toLowerCase();
  let limit = SHOWN;
  const draw = () => {
    const words = (body.querySelector("#printing-filter")?.value || "").toLowerCase().split(/\s+/).filter(Boolean);
    const match = found.filter((p) => words.every((w) => text(p).includes(w)));
    match.sort((a, b) => (b.id === chosenId) - (a.id === chosenId)); // the current one first
    grid.innerHTML =
      match.slice(0, limit).map(tile).join("") +
      (match.length > limit ? `<button type="button" class="secondary" data-more>Show more (${match.length - limit} left)</button>` : "") +
      (match.length ? "" : `<p class="muted">No printing matches.</p>`);
  };
  draw();
  body.querySelector("#printing-filter")?.addEventListener("input", () => {
    limit = SHOWN;
    draw();
  });
  // onclick, not addEventListener: the popup's body is reused for every popup
  body.onclick = async (e) => {
    if (e.target.closest("[data-more]")) {
      limit += SHOWN;
      draw();
      return;
    }
    const btn = e.target.closest("[data-printing]");
    if (btn && (await onPick(btn.dataset.printing)) !== false) closeModal();
  };
}
