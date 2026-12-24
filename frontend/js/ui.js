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
  const body = document.getElementById("modal-body");
  body.innerHTML = html;
  body.onclick = null; // a popup's own click handler ends with it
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
  // A click that opens a page or a popup replaces the hovered element, so its "mouseout" never
  // comes and the preview would stay stuck to the cursor: hide it on clicks and page changes,
  // and whenever the cursor is no longer over something with a preview.
  const hide = () => (preview.hidden = true);
  // Flip buttons on double-faced cards. Caught here, before the card's own click handler, so
  // flipping never also opens the card's popup or page.
  document.addEventListener(
    "click",
    (e) => {
      const btn = e.target.closest(".flip");
      if (!btn) return;
      e.preventDefault();
      e.stopPropagation();
      flip(btn.closest(".card-img"));
    },
    true,
  );
  document.addEventListener("click", hide, true);
  window.addEventListener("hashchange", hide);
  document.addEventListener("mousemove", (e) => {
    if (preview.hidden) return;
    if (!e.target.closest?.("[data-preview]")) return hide();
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
      ${img ? cardImage(c) : ""}
      <div>
        <h2>${esc(c.name)} <small class="mana">${esc(c.mana_cost)}</small></h2>
        <p><strong>${esc(c.type_line)}</strong></p>
        <pre>${symbolText(c.oracle_text)}</pre>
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

// Card name autocomplete: our own dropdown, positioned right under the input (a <datalist>
// is drawn by the browser wherever it likes). Arrow keys move through the names, Tab fills in
// the highlighted name (the top one by default), and Enter on an unfinished name picks it too
// before the form is submitted. `fetcher(q)` returns a list of names.
export function attachAutocomplete(input, fetcher, delay = 200) {
  const wrap = document.createElement("span");
  wrap.className = "ac-wrap";
  input.replaceWith(wrap);
  wrap.appendChild(input);
  const list = document.createElement("ul");
  list.className = "ac-list";
  list.setAttribute("role", "listbox");
  list.hidden = true;
  wrap.appendChild(list);
  input.setAttribute("autocomplete", "off");
  input.setAttribute("aria-autocomplete", "list");

  let items = [];
  let pick = 0; // highlighted item
  let timer;
  let seq = 0; // only the newest answer counts
  let pending = null; // the request in flight, so Enter can wait for it

  const show = () => {
    list.innerHTML = items
      .map((n, i) => `<li role="option" data-i="${i}" class="${i === pick ? "on" : ""}" aria-selected="${i === pick}">${esc(n)}</li>`)
      .join("");
    list.hidden = !items.length || document.activeElement !== input;
  };
  const close = () => (list.hidden = true);

  function load(q) {
    const mine = ++seq;
    pending = fetcher(q)
      .then((found) => {
        if (mine !== seq) return items;
        const before = items[pick];
        items = found.slice(0, 10);
        pick = Math.max(0, items.indexOf(before)); // keep the highlighted card if still listed
        show();
        return items;
      })
      .catch(() => items) // suggestions are best effort
      .finally(() => mine === seq && (pending = null));
    return pending;
  }

  input.addEventListener("input", () => {
    clearTimeout(timer);
    const q = input.value.trim();
    if (q.length < 2) {
      seq++;
      items = [];
      pending = null;
      return close();
    }
    timer = setTimeout(() => load(q), delay);
  });

  // The names for what is typed now, waiting for (or starting) the request if needed.
  async function current() {
    const q = input.value.trim();
    if (q.length < 2) return [];
    if (timer) {
      clearTimeout(timer);
      timer = null;
      if (!pending) return load(q);
    }
    return pending ? pending : items;
  }

  const choose = (name) => {
    input.value = name;
    items = [];
    close();
  };
  // Like the server, compare names without case, spaces and punctuation ("basris lieutenant").
  const squash = (s) => s.toLowerCase().replace(/[\s'’\-,.:!?"/&()]/g, "");
  const exact = (names) => names.some((n) => squash(n) === squash(input.value));

  input.addEventListener("keydown", async (e) => {
    if ((e.key === "ArrowDown" || e.key === "ArrowUp") && items.length) {
      e.preventDefault();
      pick = (pick + (e.key === "ArrowDown" ? 1 : items.length - 1)) % items.length;
      return show();
    }
    if (e.key === "Escape" && !list.hidden) {
      e.stopPropagation();
      return close();
    }
    if (e.key === "Tab" && !e.shiftKey && input.value.trim().length >= 2) {
      if (!items.length && !timer && !pending) return; // nothing to complete: Tab moves on
      e.preventDefault();
      const names = await current();
      if (names.length) choose(names[Math.min(pick, names.length - 1)]);
      return;
    }
    if (e.key === "Enter" && input.form) {
      e.preventDefault();
      const names = await current();
      if (names.length && !exact(names)) choose(names[Math.min(pick, names.length - 1)]);
      close();
      input.form.requestSubmit();
    }
  });
  list.addEventListener("mousedown", (e) => {
    const li = e.target.closest("li");
    if (!li) return;
    e.preventDefault(); // keep the focus in the input
    choose(items[Number(li.dataset.i)]);
  });
  // The row under the mouse is the highlighted one, so Tab and Enter take what you see.
  list.addEventListener("mousemove", (e) => {
    const li = e.target.closest("li");
    if (li && Number(li.dataset.i) !== pick) {
      pick = Number(li.dataset.i);
      show();
    }
  });
  input.addEventListener("blur", close);
  input.addEventListener("focus", show);
}

// Mana symbols -------------------------------------------------------------------------------
//
// Every symbol is drawn by `manaSymbol`, from frontend/icons/<name>.svg. File names follow
// Scryfall's: the symbol without braces or slashes, so {W} is W.svg, {2} is 2.svg, {W/U} is
// WU.svg, {2/W} is 2W.svg, {G/P} is GP.svg and {G/U/P} is GUP.svg ({∞} and {½} are INFINITY.svg
// and HALF.svg). The list of files comes from /api/icons when the app starts, so adding an SVG
// (then reloading the page) is all it takes to use it everywhere. A symbol with no file is still
// drawn: a hybrid is put together from its two halves, anything else becomes a grey disc with
// its text, in the same colours and font as the icon set.

let iconFiles = new Set(["W", "U", "B", "R", "G", "C", "Land", "WUBRG"]);

/** Called once at startup: which icon files exist. */
export async function loadIcons(fetchList) {
  try {
    iconFiles = new Set(await fetchList());
  } catch {
    /* keep the built-in list */
  }
}

export const icon = (name, cls = "") => `<img class="${cls}" src="/icons/${esc(name)}.svg" alt="" aria-hidden="true" />`;

const SYMBOL_NAMES = {
  W: "White", U: "Blue", B: "Black", R: "Red", G: "Green", C: "Colorless", S: "Snow",
  X: "X", Y: "Y", Z: "Z", T: "Tap", Q: "Untap", E: "Energy", P: "Phyrexian",
  "∞": "Infinity", "½": "Half a generic mana", CHAOS: "Chaos", HW: "Half white", HR: "Half red",
};
const SPECIAL_FILES = { "∞": "INFINITY", "½": "HALF" };
// Background of each half of a hybrid symbol drawn without its own file (the icon set's colours).
const HALF_COLORS = { W: "#f8f6d8", U: "#c1d7e9", B: "#bab1ab", R: "#e49977", G: "#a3c095", C: "#cac5c0" };

const symbolFile = (sym) => SPECIAL_FILES[sym] || sym.replace(/\//g, "");

/** "2" -> "2 generic mana", "W/U" -> "White or Blue", "G/U/P" -> "Phyrexian Green or Blue". */
function symbolTitle(sym) {
  const parts = sym.split("/");
  const phyrexian = parts.length > 1 && parts[parts.length - 1] === "P";
  const named = (phyrexian ? parts.slice(0, -1) : parts).map((p) =>
    /^\d+$/.test(p) ? `${p} generic mana` : SYMBOL_NAMES[p] || p,
  );
  return (phyrexian ? "Phyrexian " : "") + named.join(" or ");
}

/** One symbol such as "W", "2", "X", "W/U", "2/W", "G/P" or "T". `cls` adds classes ("big"). */
export function manaSymbol(sym, cls = "") {
  sym = String(sym).trim().toUpperCase();
  const file = symbolFile(sym);
  const title = esc(symbolTitle(sym));
  if (iconFiles.has(file)) {
    return `<img class="ms ${cls}" src="/icons/${esc(file)}.svg" alt="{${esc(sym)}}" title="${title}" />`;
  }
  const parts = sym.split("/");
  const phyrexian = parts.length > 1 && parts[parts.length - 1] === "P";
  const halves = phyrexian ? parts.slice(0, -1) : parts;
  if (halves.length === 2) {
    // A hybrid without its own file: a disc split corner to corner, one small symbol per half.
    const bg = (p) => HALF_COLORS[p] || HALF_COLORS.C;
    const part = (p) => manaSymbol(phyrexian ? `${p}/P` : p, "ms-part");
    return `<span class="ms ms-hybrid ${cls}" title="${title}" style="--a:${bg(halves[0])};--b:${bg(halves[1])}">${part(halves[0])}${part(halves[1])}</span>`;
  }
  const text = phyrexian ? `${halves[0]}/P` : sym;
  return `<span class="ms ms-text ${text.length > 2 ? "wide" : ""} ${cls}" title="${title}">${esc(text)}</span>`;
}

/** A price in one of Scryfall's currencies: "$1.25", "€0.90", "0.42 tix" ("" when unknown). */
export function formatPrice(value, currency) {
  if (value == null) return "";
  if (currency === "tix") return `${value.toFixed(2)} tix`;
  return `${currency === "eur" ? "€" : "$"}${value.toFixed(2)}`;
}
export const CURRENCIES = { usd: "US dollars (TCGplayer)", eur: "Euros (Cardmarket)", tix: "MTGO tix (Cardhoarder)" };

/** Card text with every {symbol} drawn as a symbol ("{T}: Add {G}."). */
export function symbolText(text) {
  return (text || "")
    .split(/(\{[^}]+\})/)
    .map((piece, i) => (i % 2 ? manaSymbol(piece.slice(1, -1)) : esc(piece)))
    .join("");
}

/** A mana cost like "{1}{B}{R}" drawn with mana symbols. Cards with two costs ("Fire // Ice")
 * show both, split by a slash. */
export function manaCost(cost) {
  const faces = (cost || "")
    .split(" // ")
    .map((face) => [...face.matchAll(/\{([^}]+)\}/g)].map((m) => manaSymbol(m[1])).join(""))
    .filter(Boolean);
  return `<span class="cost" title="${esc(cost || "")}">${faces.join(`<span class="cost-sep">/</span>`)}</span>`;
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

const ordinal = (n) => `${n}${n % 100 > 10 && n % 100 < 14 ? "th" : ["th", "st", "nd", "rd"][n % 10] || "th"}`;

/** A tournament deck as a button: a square-cornered tile with a deck icon, the player, and the
 * event, place and record underneath. Card names use round chips, so the two never look alike.
 * `d`: {id, player, event, date, standing, wins, losses, draws, archetype, note}; `side` is an
 * optional small link shown beside it (e.g. "compare"). */
export function deckButton(d, side = "") {
  const rec = d.wins != null && d.wins + (d.losses || 0) + (d.draws || 0) > 0 ? `${d.wins}-${d.losses ?? 0}${d.draws ? `-${d.draws}` : ""}` : "";
  const facts = [d.standing ? ordinal(d.standing) : "", rec, d.archetype || ""].filter(Boolean).join(" · ");
  return `<div class="deck-btn">
    <a href="#/meta/deck/${d.id}" title="Open this tournament deck">
      <svg class="deck-icon" viewBox="0 0 24 24" aria-hidden="true"><rect x="7" y="3" width="12" height="16" rx="2" /><rect x="4" y="6" width="12" height="16" rx="2" /></svg>
      <span class="deck-text"><strong>${esc(d.player || "Unknown player")}</strong>
        <span class="muted small">${esc([d.event, d.date].filter(Boolean).join(", "))}</span>
        ${facts || d.note ? `<span class="muted small">${esc([facts, d.note].filter(Boolean).join(" · "))}</span>` : ""}</span>
    </a>${side}</div>`;
}

// Double-faced cards ------------------------------------------------------------------------

// Two curved arrows, one turning each way: the flip button's symbol.
const FLIP_ICON = `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4.5 10.5a7.5 7.5 0 0 1 13-4.2" /><polyline points="18.5 2.5 18.5 7 14 7" /><path d="M19.5 13.5a7.5 7.5 0 0 1-13 4.2" /><polyline points="5.5 21.5 5.5 17 10 17" /></svg>`;

/** A card's image. Cards printed on two sides (`image_back`, from the local database or
 * `image` + `image_back` from Scryfall search) get a flip button in the bottom right corner.
 * `attrs` go on the <img> (e.g. `data-act="details"`). */
export function cardImage(c, attrs = "") {
  const front = c.image || c.image_normal;
  if (!front) return `<div class="noimg" ${attrs}>${esc(c.name)}</div>`;
  const img = `<img src="${esc(front)}" alt="${esc(c.name)}" loading="lazy" ${attrs} />`;
  if (!c.image_back) return img;
  return `<div class="card-img" data-front="${esc(front)}" data-back="${esc(c.image_back)}">${img}
    <button type="button" class="flip" title="Show the other face" aria-label="Flip card">${FLIP_ICON}</button></div>`;
}

/** A card with the picture a deck shows for it: analysis results only know the default picture,
 * the deck knows the chosen printing (the main deck's, when boards differ). */
export function withDeckPicture(collection, card) {
  const copies = collection.cards.filter((c) => c.oracle_id === card.oracle_id);
  const own = copies.find((c) => c.board === "main") || copies[0];
  return own ? { ...card, image_normal: own.image_normal, image_back: own.image_back } : card;
}

function flip(box) {
  if (!box) return;
  const back = box.classList.toggle("back");
  const src = back ? box.dataset.back : box.dataset.front;
  box.querySelector("img").src = src;
  // Anything around it that previews the card on hover now previews the face shown.
  const holder = box.closest("[data-preview]");
  if (holder) holder.dataset.preview = src;
}
