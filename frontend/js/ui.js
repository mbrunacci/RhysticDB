// Small UI helpers: escaping, toasts, modal, card hover preview, card details.

export function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

export function toast(message, kind = "info") {
  const el = document.createElement("div");
  el.className = `toast ${kind}`;
  el.textContent = message;
  document.getElementById("toasts").appendChild(el);
  setTimeout(() => el.remove(), kind === "error" ? 6000 : 3000);
}

const modal = () => document.getElementById("modal");

export function openModal(html) {
  document.getElementById("modal-body").innerHTML = html;
  modal().hidden = false;
}

export function closeModal() {
  modal().hidden = true;
  document.getElementById("modal-body").innerHTML = "";
}

export function initGlobalUi() {
  modal().addEventListener("click", (e) => {
    if (e.target === modal() || e.target.closest(".modal-close")) closeModal();
  });
  document.addEventListener("keydown", (e) => e.key === "Escape" && closeModal());
  window.addEventListener("hashchange", () => modal().hidden || closeModal()); // e.g. "Card page" link

  // Hover any element with data-preview="<image url>" to see the full card.
  const preview = document.getElementById("preview");
  document.addEventListener("mouseover", (e) => {
    const t = e.target.closest("[data-preview]");
    if (!t || !t.dataset.preview) return;
    preview.src = t.dataset.preview;
    preview.hidden = false;
  });
  document.addEventListener("mouseout", (e) => {
    if (e.target.closest("[data-preview]")) preview.hidden = true;
  });
  document.addEventListener("mousemove", (e) => {
    if (preview.hidden) return;
    const w = 250, h = 349, pad = 16;
    const x = e.clientX + pad + w > window.innerWidth ? e.clientX - w - pad : e.clientX + pad;
    const y = Math.min(e.clientY - h / 2, window.innerHeight - h - pad);
    preview.style.left = `${x}px`;
    preview.style.top = `${Math.max(pad, y)}px`;
  });
}

const SHOWN_FORMATS = ["standard", "pioneer", "modern", "legacy", "vintage", "pauper", "premodern"];

// Works for both search results (image) and local cards (image_normal).
export function cardDetailsHtml(c) {
  const img = c.image || c.image_normal;
  const legal = SHOWN_FORMATS.map((f) => {
    const s = c.legalities?.[f] || "?";
    return `<span class="leg ${s}">${f}: ${esc(s.replace("_", " "))}</span>`;
  }).join("");
  return `
    <div class="card-details">
      ${img ? `<img src="${esc(img)}" alt="${esc(c.name)}" />` : ""}
      <div>
        <h2>${esc(c.name)} <small class="mana">${esc(c.mana_cost)}</small></h2>
        <p><strong>${esc(c.type_line)}</strong></p>
        <pre>${esc(c.oracle_text)}</pre>
        ${c.set_name ? `<p class="muted">${esc(c.set_name)}${c.artist ? `, illustrated by ${esc(c.artist)}` : ""}</p>` : ""}
        <div class="legal">${legal}</div>
        <p>${c.oracle_id && !c.noPageLink ? `<a href="#/card/${esc(c.oracle_id)}">Card page (tournament play, similar cards)</a> &middot; ` : ""}
          ${c.scryfall_uri ? `<a href="${esc(c.scryfall_uri)}" target="_blank" rel="noopener">View on Scryfall</a>` : ""}</p>
      </div>
    </div>`;
}

// Card details plus its oracle tags (loaded from the local database when available).
export async function openCardModal(card) {
  openModal(cardDetailsHtml(card) + `<div id="modal-tags"></div>`);
  if (card?.oracle_id) await fillTags(document.getElementById("modal-tags"), card.oracle_id);
}

/** Fills `box` with a card's oracle tags as chips (nothing if it has none). */
export async function fillTags(box, oracleId) {
  try {
    const res = await fetch(`/api/cards/local/${encodeURIComponent(oracleId)}/tags`);
    const tags = res.ok ? await res.json() : [];
    if (box && tags.length) {
      box.innerHTML = `<h4>What it does (oracle tags)</h4><div class="chips">${tags
        .map((t) => {
          const strong = t.weight === "very_strong" || t.weight === "strong";
          const note = [(t.description || "").replace(/\[([^\]]+)\]\([^)]*\)/g, "$1"), t.annotation ? `Note: ${t.annotation}` : "", strong ? "Strong tagging: a prime example" : ""]
            .filter(Boolean)
            .join("\n");
          return `<a class="chip ${strong ? "strong" : ""}" href="${esc(t.uri || "#")}" target="_blank" rel="noopener" title="${esc(note)}">${esc(t.label)}${t.annotation ? " *" : ""}</a>`;
        })
        .join("")}</div>`;
    }
  } catch {
    /* tags are optional */
  }
}

// Debounced autocomplete into a <datalist>.
export function attachAutocomplete(input, datalist, fetcher, delay = 250) {
  let timer;
  input.addEventListener("input", () => {
    clearTimeout(timer);
    const q = input.value.trim();
    if (q.length < 2) return;
    timer = setTimeout(async () => {
      try {
        const items = await fetcher(q);
        datalist.innerHTML = items.map((n) => `<option value="${esc(n)}">`).join("");
      } catch {
        /* suggestions are best effort */
      }
    }, delay);
  });
}

// Mana symbols from frontend/icons (W U B R G C) and the Land icon.
const SYMBOLS = new Set(["W", "U", "B", "R", "G", "C", "Land"]);
export const icon = (name, cls = "") => `<img class="${cls}" src="/icons/${name}.svg" alt="" aria-hidden="true" />`;

/** A mana cost like "{1}{B}{R}" drawn with the mana symbols (generic numbers as small discs). */
export function manaCost(cost) {
  const syms = [...(cost || "").split(" // ")[0].matchAll(/\{([^}]+)\}/g)].map((m) => m[1]);
  return `<span class="cost" title="${esc(cost || "")}">${syms
    .map((x) => (SYMBOLS.has(x) ? icon(x, "ms") : `<span class="ms generic">${esc(x)}</span>`))
    .join("")}</span>`;
}

/** Colour identity letters ("UR", "" for colourless) as mana symbols. */
export const colorPips = (colors) => manaCost((colors || "C").split("").map((c) => `{${c}}`).join(""));

/** Where tournament data came from. TopDeck.gg asks for "Data provided by TopDeck.gg" with a
 * link wherever its data is shown, so that line is added whenever it is one of the sources. */
export function creditHtml(sources, extra = "") {
  if (!sources?.length) return "";
  const list = sources
    .map((s) => `${s.url ? `<a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.name)}</a>` : esc(s.name)}${s.events ? ` (${s.events} event${s.events === 1 ? "" : "s"}, ${esc(s.first || "?")} to ${esc(s.last || "?")})` : ""}`)
    .join("; ");
  const topdeck = sources.some((s) => s.source === "topdeck")
    ? ` Data provided by <a href="https://topdeck.gg" target="_blank" rel="noopener">TopDeck.gg</a>.`
    : "";
  return `<p class="muted small credit">Decklists: ${list}.${topdeck} ${extra}</p>`;
}

export const pct = (v, digits = 0) => (v == null ? "n/a" : `${(v * 100).toFixed(digits)}%`);
