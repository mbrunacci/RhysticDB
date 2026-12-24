// Browsing pages: the Meta overview, archetypes, tournament decks, cards and deck comparisons.
// Tournament decks are read straight from the tournament tables; "Copy to my decks" makes a
// normal deck of your own from the list.
import { api } from "../api.js";
import { formatName } from "../state.js";
import { cardDetailsHtml, cardImage, colorPips, creditHtml, deckButton, esc, fillTags, manaCost, pct, toast } from "../ui.js";

const TYPE_ORDER = ["Creature", "Planeswalker", "Battle", "Instant", "Sorcery", "Artifact", "Enchantment", "Land"];
const typeOf = (c) => TYPE_ORDER.find((t) => (c.type_line || "").split(" // ")[0].includes(t)) || "Other";
const record = (r) => (r && r.wins != null ? `${r.wins}-${r.losses ?? 0}${r.draws ? `-${r.draws}` : ""}` : "");
const place = (n) => (n == null ? "" : `${n}${["th", "st", "nd", "rd"][n % 100 > 10 && n % 100 < 14 ? 0 : Math.min(n % 10, 4) % 4] || "th"}`);

/** A card name that links to its page and previews the image on hover. */
export const cardLink = (c) =>
  `<a href="#/card/${esc(c.oracle_id)}" data-preview="${esc(c.image_normal || "")}">${esc(c.name || c.oracle_id)}</a>`;
const archLink = (fmt, id, label) => `<a href="#/meta/${esc(fmt)}/a/${id}">${esc(label)}</a>`;
const winText = (wr) => (wr ? `${pct(wr.win_rate, 1)} <span class="muted small">(${wr.games.toLocaleString()} games)</span>` : `<span class="muted">n/a</span>`);

/** Win rate cell coloured from red (below 50%) to green (above). */
function rateCell(m) {
  if (!m) return `<td class="num muted">n/a</td>`;
  const d = Math.max(-1, Math.min(1, (m.win_rate - 0.5) / 0.12));
  const bg = d >= 0 ? `rgba(63,185,80,${(d * 0.45).toFixed(2)})` : `rgba(229,83,75,${(-d * 0.45).toFixed(2)})`;
  return `<td class="num" style="background:${bg}" title="${m.games} games, 95% interval ${pct(m.interval?.[0], 1)} to ${pct(m.interval?.[1], 1)}">${pct(m.win_rate, 1)}</td>`;
}

async function load(root, path) {
  root.innerHTML = `<p class="muted">Loading...</p>`;
  try {
    return await api(path);
  } catch (e) {
    root.innerHTML = `<p class="error">${esc(e.message)}</p>`;
    return null;
  }
}

/** Options for "compare with one of my decks" pickers. */
async function myDeckOptions(fmt) {
  const decks = (await api("/api/collections?kind=deck")).filter((d) => d.counts?.main ?? true);
  decks.sort((a, b) => (b.format === fmt) - (a.format === fmt) || a.name.localeCompare(b.name));
  return decks.map((d) => `<option value="${d.id}">${esc(d.name)}${d.format ? ` (${esc(formatName(d.format))})` : ""}</option>`).join("");
}

function bindCompare(root, ref) {
  root.querySelector("#compare-go")?.addEventListener("click", () => {
    const id = root.querySelector("#compare-mine").value;
    if (id) location.hash = `#/compare/c:${id}/${ref}`;
  });
}

const compareBox = (options) =>
  options
    ? `<div class="row"><label>Compare with my deck <select id="compare-mine">${options}</select></label><button id="compare-go" class="secondary">Compare</button></div>`
    : "";

// Meta overview -----------------------------------------------------------------------------

export async function renderMeta(root, fmt) {
  const status = await load(root, "/api/meta/status");
  if (!status) return;
  // Only formats with downloaded decklists, the one with the most data first.
  const formats = status.filter((s) => s.lists).sort((a, b) => b.lists - a.lists);
  if (!formats.length) {
    root.innerHTML = `<h2>Meta</h2><p class="muted">No tournament data yet. Get some on the <a href="#/downloads">Downloads page</a>.</p>`;
    return;
  }
  fmt = fmt || formats[0].format;
  root.innerHTML = `<h2>Meta</h2>
    <nav class="tabs" aria-label="Formats">${formats.map((f) => `<a href="#/meta/${f.format}" ${f.format === fmt ? `class="current" aria-current="page"` : ""}>${esc(f.name)} <span class="small">(${f.lists.toLocaleString()} lists)</span></a>`).join("")}</nav>
    <div id="meta-body"><p class="muted">Loading archetypes (the first visit after a start can take a minute)...</p></div>`;
  const body = root.querySelector("#meta-body");
  if (!formats.some((f) => f.format === fmt)) {
    // e.g. an old link or bookmark
    body.innerHTML = `<p class="muted">No ${esc(formatName(fmt))} decklists on this computer yet. Get some on the <a href="#/downloads">Downloads page</a>.</p>`;
    return;
  }
  let data;
  try {
    data = await api(`/api/meta/${fmt}/archetypes`);
  } catch (e) {
    body.innerHTML = `<p class="error">${esc(e.message)}</p>`;
    return;
  }
  if (!data.archetypes.length) {
    body.innerHTML = `<p class="muted">No archetypes for ${esc(formatName(fmt))} yet. Find them on the <a href="#/downloads">Downloads page</a>.</p>`;
    return;
  }
  const src = status.find((s) => s.format === fmt);
  const rows = data.archetypes
    .map(
      (a) => `<tr>
        <td class="left">${colorPips(a.colors)}</td>
        <td class="left">${archLink(fmt, a.id, a.label)}</td>
        <td class="left">${esc(a.playstyle || "")}</td>
        <td class="num">${pct(a.share, 1)}</td><td class="num">${a.decks.toLocaleString()}</td>
        <td class="num">${a.win_rate ? pct(a.win_rate.win_rate, 1) : "n/a"}</td>
        <td class="left small muted">${a.cards.slice(0, 4).map((c) => esc(c.name)).join(", ")}</td>
      </tr>`,
    )
    .join("");
  body.innerHTML = `
    <p class="muted small">${data.archetypes.length} archetypes found by clustering ${data.decks.toLocaleString()} decklists from ${esc(src?.first || "?")} to ${esc(src?.last || "?")};
      ${pct(data.other, 1)} of lists fit none. Win rates are from Swiss rounds, mirrors left out.</p>
    <table class="data wide"><thead><tr><th></th><th class="left">Archetype</th><th class="left">Style</th><th>Share</th><th>Decks</th><th>Win rate</th><th class="left">Typical cards</th></tr></thead>
      <tbody>${rows}</tbody></table>
    <div id="meta-credit"></div>`;
  // Sources (with the TopDeck.gg credit when it is one of them) come from any archetype page.
  try {
    const first = await api(`/api/meta/${fmt}/archetypes/${data.archetypes[0].id}`);
    body.querySelector("#meta-credit").innerHTML = creditHtml(first.sources);
  } catch {
    /* credit line is best effort */
  }
}

// Archetype ---------------------------------------------------------------------------------

export async function renderArchetype(root, fmt, id) {
  const a = await load(root, `/api/meta/${fmt}/archetypes/${id}`);
  if (!a) return;
  const wr = a.win_rate;
  const typical = a.typical
    .map((c) => `<tr><td class="left">${cardLink(c)}</td><td class="left">${manaCost(c.mana_cost)}</td><td class="num">${pct(c.share)}</td><td class="num">${c.copies ?? ""}</td><td class="num muted">${pct(c.overall, 1)}</td></tr>`)
    .join("");
  const matchups = a.matchups
    .map((m) => `<tr><td class="left">${archLink(fmt, m.id, m.label)}</td><td class="num muted">${pct(m.field_share, 1)}</td>${rateCell(m)}<td class="num muted">${m.games}</td></tr>`)
    .join("");
  const lists = a.lists
    .map((d) => deckButton({ id: d.id, player: d.player_name, event: d.name, date: d.start_date, standing: d.standing, wins: d.wins, losses: d.losses, draws: d.draws }))
    .join("");
  root.innerHTML = `
    <p class="small"><a href="#/meta/${esc(fmt)}">${esc(formatName(fmt))} meta</a></p>
    <div class="title-row"><h2>${colorPips(a.colors)} ${esc(a.label)}</h2><span class="badge">${esc(a.playstyle || "")}</span></div>
    <div class="tiles">
      <div class="tile-stat"><div class="tile-value">${pct(a.share, 1)}</div><div class="tile-label">of ${esc(formatName(fmt))} lists (${a.decks.toLocaleString()})</div></div>
      ${wr ? `<div class="tile-stat" title="95% interval ${pct(wr.interval[0], 1)} to ${pct(wr.interval[1], 1)}"><div class="tile-value">${pct(wr.win_rate, 1)}</div><div class="tile-label">win rate over ${wr.games.toLocaleString()} games</div></div>` : ""}
      ${wr?.expected != null ? `<div class="tile-stat" title="Bradley-Terry strength against the field as it was"><div class="tile-value">${pct(wr.expected, 1)}</div><div class="tile-label">expected against the field</div></div>` : ""}
    </div>
    <div class="row"><a class="button secondary" href="#/compare/a:${esc(fmt)}:${a.id}">Compare tags with my deck</a></div>
    <div class="two-col">
      <section><h3>Typical cards</h3>
        <table class="data wide"><thead><tr><th class="left">Card</th><th class="left">Cost</th><th title="Share of its decks that play it">In decks</th><th title="Average copies in decks that play it">Copies</th><th title="Share of all the format's decks">Format</th></tr></thead><tbody>${typical}</tbody></table>
      </section>
      <section><h3>Matchups</h3>
        ${matchups ? `<table class="data wide"><thead><tr><th class="left">Against</th><th title="Share of the field">Field</th><th>Win rate</th><th>Games</th></tr></thead><tbody>${matchups}</tbody></table>
          <p class="muted small">Pulled towards 50% when there are few games; only matchups with 10 games or more.</p>` : `<p class="muted">Not enough matches.</p>`}
      </section>
    </div>
    <h3>Recent decklists</h3>
    <div class="deck-grid">${lists}</div>
    <p class="muted small">Archetypes are found automatically from the decklists. The archive ends in June 2025, so later bans aren't reflected.</p>
    ${creditHtml(a.sources)}`;
}

// Tournament deck ---------------------------------------------------------------------------

function exportText(cards) {
  const main = cards.filter((c) => c.board === "main").map((c) => `${c.quantity} ${c.name}`);
  const side = cards.filter((c) => c.board === "side").map((c) => `${c.quantity} ${c.name}`);
  return [...main, ...(side.length ? ["", "Sideboard", ...side] : [])].join("\n");
}

export async function renderMetaDeck(root, id) {
  const d = await load(root, `/api/meta/decks/${id}`);
  if (!d) return;
  const options = await myDeckOptions(d.format).catch(() => "");
  const board = (b) => {
    const cards = d.cards.filter((c) => c.board === b);
    if (!cards.length) return "";
    const groups = new Map();
    for (const c of cards) {
      const g = b === "side" ? "Sideboard" : typeOf(c);
      if (!groups.has(g)) groups.set(g, []);
      groups.get(g).push(c);
    }
    const order = [...TYPE_ORDER, "Other", "Sideboard"];
    return [...groups]
      .sort((x, y) => order.indexOf(x[0]) - order.indexOf(y[0]))
      .map(([g, list]) => `<div class="group"><h4>${g} (${list.reduce((s, c) => s + c.quantity, 0)})</h4>
        <div class="rows">${list.map((c) => `<div class="card-row"><span class="qty">${c.quantity}</span>${cardLink(c)}<span class="spacer"></span>${manaCost(c.mana_cost)}</div>`).join("")}</div></div>`)
      .join("");
  };
  const who = d.player || "Unknown player";
  root.innerHTML = `
    <p class="small"><a href="#/meta/${esc(d.format)}">${esc(formatName(d.format))} meta</a>${d.archetype ? ` / ${archLink(d.format, d.archetype.id, d.archetype.label)}` : ""}</p>
    <div class="title-row"><h2>${esc(who)}</h2><span class="badge">tournament deck</span></div>
    <p>${esc(d.event.name || "")}${d.event.date ? `, ${esc(d.event.date)}` : ""}${d.event.players ? `, ${d.event.players} players` : ""}.
      ${d.standing ? `Finished ${place(d.standing)}` : ""}${record(d.record) ? ` (${record(d.record)} in Swiss)` : ""}.
      ${d.archetype ? `Archetype: ${archLink(d.format, d.archetype.id, d.archetype.label)} <span class="muted small">(${pct(d.archetype.similarity)} similar)</span>` : `<span class="muted">Fits no archetype.</span>`}</p>
    <div class="row toolbar">
      <button id="copy-deck">Copy to my decks</button>
      <button id="copy-text" class="secondary">Copy list as text</button>
      <span class="spacer"></span>${compareBox(options)}
    </div>
    <p class="muted">Main deck ${d.counts.main} &middot; Sideboard ${d.counts.side}</p>
    <div class="columns">${board("main")}${board("side")}</div>
    ${creditHtml(d.sources)}`;
  const text = exportText(d.cards);
  root.querySelector("#copy-text").addEventListener("click", async () => {
    await navigator.clipboard.writeText(text);
    toast("Copied");
  });
  root.querySelector("#copy-deck").addEventListener("click", async () => {
    const name = prompt("Name for your copy:", `${d.archetype?.label || "Deck"} (${who})`);
    if (name === null) return;
    try {
      const made = await api("/api/collections", { method: "POST", body: { kind: "deck", name, format: d.format, list: text, description: `Copied from ${who}, ${d.event.name || ""} ${d.event.date || ""}.`.trim() } });
      toast(`Created ${made.name}`);
      location.hash = `#/c/${made.id}`;
    } catch (e) {
      toast(e.message, "error");
    }
  });
  bindCompare(root, `m:${id}`);
}

// Card --------------------------------------------------------------------------------------

export async function renderCard(root, oid, fmt) {
  const m = await load(root, `/api/cards/${encodeURIComponent(oid)}/meta${fmt ? `?format=${fmt}` : ""}`);
  if (!m) return;
  const f = m.format;
  const picker = m.formats.length
    ? `<div class="row">${m.formats.map((x) => `<a class="badge plain ${x.format === f ? "active" : ""}" href="#/card/${esc(oid)}/${x.format}" title="${esc(x.legality.replace("_", " "))}">${esc(formatName(x.format))}: ${x.decks.toLocaleString()} lists</a>`).join("")}</div>`
    : "";
  let body = `<p class="muted">No tournament data for this card.</p>`;
  if (m.decks != null) {
    const archs = m.archetypes
      .map((a) => `<tr><td class="left">${archLink(f, a.id, a.label)}</td><td class="num">${a.decks.toLocaleString()}</td><td class="num">${pct(a.of_archetype)}</td><td class="num muted">${pct(a.of_card)}</td></tr>`)
      .join("");
    const tile = (c, sub) => `<a class="mini" href="#/card/${esc(c.oracle_id)}" data-preview="${esc(c.image_normal || "")}">
        ${cardImage(c)}<div class="small">${sub}</div></a>`;
    body = `
      <div class="tiles">
        <div class="tile-stat"><div class="tile-value">${pct(m.share, 1)}</div><div class="tile-label">of ${esc(formatName(f))} lists (${m.decks.toLocaleString()} of ${m.total.toLocaleString()})</div></div>
        ${m.copies ? `<div class="tile-stat"><div class="tile-value">${m.copies}</div><div class="tile-label">average copies when played</div></div>` : ""}
      </div>
      ${archs ? `<h3>Archetypes that play it</h3><table class="data wide"><thead><tr><th class="left">Archetype</th><th>Lists</th><th title="Share of that archetype's lists">Of archetype</th><th title="Share of the lists playing this card">Of card</th></tr></thead><tbody>${archs}</tbody></table>` : ""}
      ${m.played_with.length ? `<h3>Played with most</h3><p class="muted small">Cards that show up with it far more often than chance (NPMI), seen together in at least 20 lists.</p>
        <div class="mini-grid">${m.played_with.map((c) => tile(c, `NPMI ${c.npmi.toFixed(2)}, ${c.together.toLocaleString()} lists`)).join("")}</div>` : ""}
      ${m.similar.length ? `<h3>Cards like it</h3><p class="muted small">Closest by rules text, types and tags among cards legal in ${esc(formatName(f))}, with how many tournament lists play each.</p>
        <div class="mini-grid">${m.similar.map((c) => tile(c, `${pct(c.similarity)} alike, ${c.decks.toLocaleString()} lists${c.shares?.length ? `<br /><span class="muted">${esc(c.shares.join(", "))}</span>` : ""}`)).join("")}</div>` : ""}
      ${creditHtml(m.sources)}`;
  }
  root.innerHTML = `
    ${cardDetailsHtml({ ...m.card, noPageLink: true })}
    <div id="card-tags"></div>
    ${picker}
    ${body}`;
  fillTags(root.querySelector("#card-tags"), oid);
}

// Comparing decks ---------------------------------------------------------------------------

export async function renderCompare(root, a, b) {
  const decks = await load(root, "/api/collections?kind=deck");
  if (!decks) return;
  const aId = a?.startsWith("c:") ? Number(a.slice(2)) : decks[0]?.id;
  const mine = decks.find((d) => d.id === aId);
  if (!mine) {
    root.innerHTML = `<h2>Compare decks</h2><p class="muted">Make a deck first.</p>`;
    return;
  }
  // Side B choices: another of your decks, or an archetype of side A's format.
  let archetypes = [];
  if (mine.format) archetypes = (await api(`/api/meta/${mine.format}/archetypes`).catch(() => ({ archetypes: [] }))).archetypes;
  const opt = (value, label) => `<option value="${esc(value)}" ${value === b ? "selected" : ""}>${esc(label)}</option>`;
  const bOptions = `<option value="">Choose...</option>
    <optgroup label="My decks">${decks.filter((d) => d.id !== aId).map((d) => opt(`c:${d.id}`, d.name)).join("")}</optgroup>
    ${archetypes.length ? `<optgroup label="${esc(formatName(mine.format))} archetypes (average of their lists)">${archetypes.map((x) => opt(`a:${mine.format}:${x.id}`, x.label)).join("")}</optgroup>` : ""}
    ${b && b.startsWith("m:") ? `<optgroup label="Tournament deck">${opt(b, "The tournament deck you came from")}</optgroup>` : ""}`;
  root.innerHTML = `
    <h2>Compare decks</h2>
    <p class="muted small">Side by side, per 60 cards (main deck only): lands, mana value, the curve and what the cards do (Scryfall Tagger tags).
      An archetype counts as the average of its tournament lists.</p>
    <div class="row toolbar">
      <select id="cmp-a">${decks.map((d) => `<option value="${d.id}" ${d.id === aId ? "selected" : ""}>${esc(d.name)}</option>`).join("")}</select>
      <span>against</span>
      <select id="cmp-b">${bOptions}</select>
    </div>
    <div id="cmp-body">${b ? `<p class="muted">Comparing...</p>` : `<p class="muted">Choose what to compare with.</p>`}</div>`;
  const go = (bRef) => (location.hash = `#/compare/c:${root.querySelector("#cmp-a").value}${bRef ? `/${bRef}` : ""}`);
  root.querySelector("#cmp-a").addEventListener("change", () => go(b && !b.startsWith("a:") ? b : ""));
  root.querySelector("#cmp-b").addEventListener("change", (e) => go(e.target.value));
  if (!b) return;
  const body = root.querySelector("#cmp-body");
  let r;
  try {
    r = await api(`/api/compare?a=c:${aId}&b=${encodeURIComponent(b)}`);
  } catch (e) {
    body.innerHTML = `<p class="error">${esc(e.message)}</p>`;
    return;
  }
  body.innerHTML = compareHtml(r);
  const chosen = root.querySelector("#cmp-b").selectedOptions[0];
  if (chosen && b.startsWith("m:")) chosen.textContent = r.sides[1].name;
  body.querySelector("#cmp-all")?.addEventListener("click", (e) => {
    body.querySelectorAll("tr.extra").forEach((tr) => (tr.hidden = false));
    e.target.remove();
  });
}

function compareHtml(r) {
  const [A, B] = r.sides;
  const sideName = (s) => `<a href="${esc(s.link)}">${esc(s.name)}</a> <span class="muted small">${esc(s.kind)}${s.lists > 1 ? ` of ${s.lists.toLocaleString()} lists` : ""}</span>`;
  const maxDiff = Math.max(1, ...r.rows.filter((x) => x.group === "tags").map((x) => Math.abs(x.diff)));
  const names = (cards) => cards.map((c) => `${c.quantity} ${c.name}`).join("\n");
  const SHOWN = 25;
  let tagIndex = 0;
  const rows = (group) =>
    r.rows
      .filter((x) => x.group === group)
      .map((x) => {
        const extra = group === "tags" && tagIndex++ >= SHOWN;
        const w = Math.min(50, (Math.abs(x.diff) / (group === "tags" ? maxDiff : Math.max(Math.abs(x.a), Math.abs(x.b), 1))) * 50);
        const bar = `<div class="diff-bar"><span class="${x.diff >= 0 ? "pos" : "neg"}" style="width:${w.toFixed(1)}%"></span></div>`;
        const cardsA = x.a_cards.length ? `<div class="muted small cards-line">${esc(x.a_cards.slice(0, 4).map((c) => c.name).join(", "))}${x.a_cards.length > 4 ? ", ..." : ""}</div>` : "";
        return `<tr class="${extra ? "extra" : ""}" ${extra ? "hidden" : ""}>
          <td class="left">${esc(x.label)}${cardsA}</td>
          <td class="num" title="${esc(names(x.a_cards))}">${x.a}</td>
          <td class="num" title="${esc(names(x.b_cards))}">${x.b}</td>
          <td class="num ${x.diff > 0 ? "up" : x.diff < 0 ? "down" : "muted"}">${x.diff > 0 ? "+" : ""}${x.diff}</td>
          <td>${bar}</td></tr>`;
      })
      .join("");
  const tagCount = r.rows.filter((x) => x.group === "tags").length;
  const head = `<thead><tr><th class="left"></th><th>${esc(A.name)}</th><th>${esc(B.name)}</th><th>Difference</th><th class="bar-col"></th></tr></thead>`;
  return `
    <p>${sideName(A)}<br />against ${sideName(B)}</p>
    <table class="data wide cmp2">${head}
      <tbody><tr class="grp"><td colspan="5">Basics</td></tr>${rows("basics")}
      <tr class="grp"><td colspan="5">Curve (spells by mana value)</td></tr>${rows("curve")}
      <tr class="grp"><td colspan="5">What the cards do (tags), biggest differences first</td></tr>${rows("tags")}</tbody>
    </table>
    ${tagCount > SHOWN ? `<button id="cmp-all" class="secondary">Show all ${tagCount} tags</button>` : ""}
    <p class="muted small">Hover a number to see the cards behind it. Tags from Scryfall Tagger; hidden tags are left out.</p>
    ${creditHtml(r.sources)}`;
}
