// Suggestions tab: cards that competitive decks play alongside this deck's cards, and how
// the deck compares with the most similar competitive lists. Data: imported tournaments.
import { api } from "../api.js";
import { formatName } from "../state.js";
import { esc, openCardModal, toast } from "../ui.js";

const chosenFormat = {}; // collection id -> format picked here when the deck has none

function synergyWords(v) {
  if (v == null) return "not enough data";
  if (v >= 0.4) return "very coherent: these cards are usually played together";
  if (v >= 0.2) return "coherent";
  if (v >= 0) return "loose: some cards rarely meet in competitive decks";
  return "mixed: cards from decks that usually don't overlap";
}

export async function renderSuggestions(panel, collection, apply) {
  const fmt = chosenFormat[collection.id] || collection.format || "";
  panel.innerHTML = `<p class="muted">Analysing competitive decks... The first time after the server starts can take up to half a minute.</p>`;
  let r;
  try {
    const q = fmt ? `?format=${encodeURIComponent(fmt)}` : "";
    r = await api(`/api/collections/${collection.id}/suggestions${q}`);
  } catch (e) {
    panel.innerHTML = `<p class="error">${esc(e.message)}</p>`;
    return;
  }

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

  const addButtons = collection.kind === "deck"
    ? `<button data-add="main" title="Add one copy to the main deck">+ Main</button><button data-add="side" class="secondary" title="Add one copy to the sideboard">+ Side</button>`
    : `<button data-add="main" title="Add to the cube">+ Add</button>`;
  const tiles = r.suggestions
    .map(
      (s) => `
      <div class="tile sugg" data-oid="${esc(s.oracle_id)}">
        ${s.image_normal ? `<img src="${esc(s.image_normal)}" alt="${esc(s.name)}" loading="lazy" data-details />` : `<div class="noimg" data-details>${esc(s.name)}</div>`}
        <div class="sugg-why">
          <div><strong>${esc(s.name)}</strong></div>
          <div class="muted small">in ${s.decks.toLocaleString()} decks (${(s.share * 100).toFixed(1)}%)</div>
          ${s.because.length ? `<div class="small">often with ${s.because.map((b) => esc(b.name)).join(", ")}</div>` : ""}
        </div>
        <div class="tile-bar"><span class="have">fit ${s.score.toFixed(2)}</span><span class="spacer"></span>${addButtons}</div>
      </div>`,
    )
    .join("");

  const cmp = r.comparison;
  const rows = cmp.rows
    .map(
      (row) => `<tr class="${row.outside ? "off" : ""}">
        <td>${esc(row.label)}${row.same_as.length ? ` <span class="muted small" title="${esc(row.same_as.join(", "))}">+${row.same_as.length} similar tag${row.same_as.length > 1 ? "s" : ""}</span>` : ""}</td>
        <td class="num">${row.you}</td>
        <td class="num">${row.typical}</td>
        <td class="num muted">${row.low} to ${row.high}</td>
        <td>${row.outside ? `<span class="flag warning" title="Outside the middle half of similar decks">!</span> ${row.you < row.low ? "fewer" : "more"}` : "typical"}</td>
      </tr>`,
    )
    .join("");

  const pct = (v) => `${Math.round(v * 100)}%`;
  const arch = r.archetypes || [];
  const best = arch[0];
  const archRows = arch
    .map((a, i) => {
      const played = a.cards.filter((c) => c.in_deck).length;
      const fit = a.fits
        ? `<span class="chip strong" title="As similar as the archetype's own decks">fits</span>`
        : i === 0 ? `<span class="chip" title="Closest, but less similar than most of its decks">loose match</span>` : "";
      return `<tr>
        <td>${esc(a.label)} ${fit}</td>
        <td class="num">${pct(a.similarity)}</td>
        <td class="num">${(a.share * 100).toFixed(1)}% <span class="muted small">(${a.decks.toLocaleString()})</span></td>
        <td class="num">${played} of ${a.cards.length}</td>
      </tr>`;
    })
    .join("");
  const missing = best ? best.cards.filter((c) => !c.in_deck && c.share >= 0.5) : [];
  const missingList = missing
    .map(
      (c) => `<li data-oid="${esc(c.oracle_id)}"><span>${esc(c.name)}</span> <span class="muted small">in ${pct(c.share)} of its decks</span>
        <span class="spacer"></span>${addButtons}</li>`,
    )
    .join("");
  const archSection = arch.length
    ? `<h3>Closest archetypes</h3>
      <p class="muted small">Archetypes are groups of tournament decks that play mostly the same cards, found automatically from the decklists (no source labels them). Similarity compares card choices, weighting rare cards more than staples.</p>
      <table class="data cmp arch">
        <thead><tr><th>Archetype</th><th>Similarity</th><th>Share of decks</th><th>Its typical cards you play</th></tr></thead>
        <tbody>${archRows}</tbody>
      </table>
      ${best && !best.fits ? `<p class="small">Your deck isn't much like any tournament archetype (closest: ${pct(best.similarity)} similar), which is normal for a niche deck. The cards below are what the nearest one plays.</p>` : ""}
      ${missing.length ? `<p class="small">Cards most <strong>${esc(best.label)}</strong> decks play that yours doesn't:</p><ul class="arch-missing" id="arch-missing">${missingList}</ul>` : ""}`
    : `<p class="muted small">No archetypes for ${esc(formatName(r.format))} yet. In <code>backend/</code> run <code>uv run python -m rhysticdb.meta archetypes --format ${esc(r.format)}</code> to find them.</p>`;

  const syn = r.synergy;
  const credits = r.sources
    .map((s) => `${s.url ? `<a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.name)}</a>` : esc(s.name)} (${s.events} events, ${esc(s.first || "?")} to ${esc(s.last || "?")})`)
    .join("; ");

  panel.innerHTML = `
    <div class="row toolbar">${formatPicker}</div>
    <div class="tiles">
      <div class="tile-stat"><div class="tile-value">${r.decks.toLocaleString()}</div><div class="tile-label">${esc(formatName(r.format))} decklists compared</div></div>
      <div class="tile-stat" title="Average normalised pointwise mutual information of the deck's card pairs, from -1 to 1"><div class="tile-value">${syn.synergy == null ? "n/a" : syn.synergy.toFixed(2)}</div><div class="tile-label">synergy: ${synergyWords(syn.synergy)}</div></div>
      <div class="tile-stat"><div class="tile-value">${Math.round(syn.coverage * 100)}%</div><div class="tile-label">of card pairs seen in tournament decks</div></div>
    </div>
    ${archSection}
    ${r.unplayed.length ? `<p class="muted small">No tournament deck plays ${r.unplayed.map((c) => esc(c.name)).join(", ")}, so they don't steer the suggestions. That's normal for niche picks.</p>` : ""}
    <h3>Suggested cards</h3>
    <p class="muted small">Cards that competitive decks play most often together with yours, legal in ${esc(formatName(r.format))}. "Fit" is their average synergy with your cards.</p>
    ${r.suggestions.length ? `<section class="grid" id="sugg-grid">${tiles}</section>` : `<p class="muted">No suggestions yet: none of these cards appear together in the imported decks.</p>`}
    <h3>Compared with similar decks</h3>
    <p class="muted small">Per ${cmp.per} cards, against the ${cmp.neighbours.length} most similar tournament lists (median similarity ${cmp.median_similarity ?? "n/a"}). "Typical" is their median; the range is their middle half.</p>
    <table class="data cmp">
      <thead><tr><th>What</th><th>You</th><th>Typical</th><th>Range</th><th></th></tr></thead>
      <tbody>${rows}</tbody>
    </table>
    <p class="muted small">Decklists: ${credits}. Data provided by these sources; tags from Scryfall Tagger.</p>`;

  bindPicker();
  async function addCard(oid, board) {
    try {
      const res = await api(`/api/collections/${collection.id}/cards`, {
        method: "POST",
        body: { oracle_id: oid, board, quantity: 1 },
      });
      toast(`Added ${res.added.name}`);
      apply(res.collection); // re-renders the page, which refreshes the suggestions
    } catch (err) {
      toast(err.message, "error");
    }
  }
  panel.querySelector("#arch-missing")?.addEventListener("click", (e) => {
    const btn = e.target.closest("[data-add]");
    const row = e.target.closest("[data-oid]");
    if (btn && row) addCard(row.dataset.oid, btn.dataset.add);
  });
  panel.querySelector("#sugg-grid")?.addEventListener("click", async (e) => {
    const tile = e.target.closest("[data-oid]");
    if (!tile) return;
    const btn = e.target.closest("[data-add]");
    if (btn) {
      await addCard(tile.dataset.oid, btn.dataset.add);
    } else if (e.target.closest("[data-details]")) {
      const s = r.suggestions.find((x) => x.oracle_id === tile.dataset.oid);
      const card = collection.cards.find((c) => c.oracle_id === s.oracle_id);
      openCardModal(card || { oracle_id: s.oracle_id, name: s.name, image_normal: s.image_normal });
    }
  });

  function bindPicker() {
    panel.querySelector("#sugg-format")?.addEventListener("change", (e) => {
      chosenFormat[collection.id] = e.target.value;
      renderSuggestions(panel, collection, apply);
    });
  }
}
