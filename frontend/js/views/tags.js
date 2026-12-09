// Tag breakdown of a deck/cube, from Scryfall Tagger oracle tags (https://scryfall.com/docs/api/tags).
// Non-functional tags (names, print cycles, errata, trivia) are hidden by default; any tag can
// be hidden or shown by you. Choices are stored by tag id on the server.
import { api } from "../api.js";
import { esc, toast } from "../ui.js";

const opts = { boards: "main", rollup: true, showHidden: false, filter: "", showAll: false };
const LIMIT = 40;

// Tagger descriptions use markdown links like [pure draw](pure-draw): keep the text.
export const plain = (s) => (s || "").replace(/\[([^\]]+)\]\([^)]*\)/g, "$1");

async function setVisibility(tagId, hidden) {
  return api(`/api/tags/${encodeURIComponent(tagId)}/visibility`, { method: "PUT", body: { hidden } });
}

export async function renderTags(panel, collection) {
  if (collection.kind !== "deck") opts.boards = "main"; // cubes have no sideboard
  panel.innerHTML = `<p class="muted">Loading tags...</p>`;
  let data;
  try {
    data = await api(`/api/collections/${collection.id}/tags?boards=${opts.boards}&rollup=${opts.rollup}&include_hidden=${opts.showHidden}`);
  } catch (e) {
    panel.innerHTML = `<p class="error">${esc(e.message)}</p>`;
    return;
  }
  if (!data.available) {
    panel.innerHTML = `
      <div class="banner">No oracle tags in the local database yet. In <code>backend/</code> run
      <code>uv run rhysticdb bulk download oracle_tags</code> then <code>uv run rhysticdb cards import</code>, and reload.</div>`;
    return;
  }
  const refetch = () => renderTags(panel, collection);

  const row = (t) => `
    <details class="tag-row ${t.hidden ? "is-hidden" : ""}" data-tag="${esc(t.id)}">
      <summary>
        <span class="tag-label">${esc(t.label)}${t.direct ? "" : ` <span class="badge plain" title="No card has this tag itself; it collects cards from its child tags">parent tag</span>`}${
          t.hidden ? ` <span class="badge plain hidden-badge" title="${esc(t.reason || "")}">hidden</span>` : ""
        }</span>
        <span class="tag-bar" title="${Math.round(t.share * 100)}% of the cards"><span style="width:${Math.max(2, t.share * 100)}%"></span></span>
        <span class="tag-count">${t.cards.length} card${t.cards.length === 1 ? "" : "s"}, ${t.copies} cop${t.copies === 1 ? "y" : "ies"}</span>
        <button class="icon tag-toggle" data-hide="${t.hidden ? "false" : "true"}" title="${t.hidden ? "Show this tag again" : "Hide this tag everywhere (you can undo it under Hidden tags)"}">${t.hidden ? "Show" : "Hide"}</button>
      </summary>
      <div class="tag-body">
        <p class="muted small">${t.description ? esc(plain(t.description)) + " " : ""}${t.uri ? `<a href="${esc(t.uri)}" target="_blank" rel="noopener">Open in Tagger</a>` : ""}${t.reason ? ` <span>(${esc(t.reason)})</span>` : ""}</p>
        <ul class="tag-cards">${t.cards
          .map(
            (c) => `<li><span data-preview="${esc(c.image_normal || "")}">${c.quantity} ${esc(c.name)}</span>${
              c.strong ? ` <span class="key" title="Strong tagging: a prime example of this tag">key card</span>` : ""
            }${c.direct ? "" : ` <span class="muted small">(via a child tag)</span>`}</li>`,
          )
          .join("")}</ul>
      </div>
    </details>`;

  const draw = () => {
    const q = opts.filter.trim().toLowerCase();
    const shown = data.tags.filter((t) => !q || t.label.toLowerCase().includes(q) || t.cards.some((c) => (c.name || "").toLowerCase().includes(q)));
    const visible = opts.showAll || q ? shown : shown.slice(0, LIMIT);
    panel.querySelector("#tag-list").innerHTML = visible.length
      ? visible.map(row).join("") + (visible.length < shown.length ? `<button id="tags-more" class="secondary">Show all ${shown.length} tags</button>` : "")
      : `<p class="muted">No tags match.</p>`;
    panel.querySelector("#tags-more")?.addEventListener("click", () => {
      opts.showAll = true;
      draw();
    });
  };

  panel.innerHTML = `
    <div class="row toolbar">
      <label>Cards <select id="tags-boards">
        <option value="main" ${opts.boards === "main" ? "selected" : ""}>Main deck</option>
        ${collection.kind === "deck" ? `<option value="main,side" ${opts.boards === "main,side" ? "selected" : ""}>Main + sideboard</option>` : ""}
      </select></label>
      <label title="Also count each card under the broader parent tags, e.g. spot removal under removal"><input type="checkbox" id="tags-rollup" ${opts.rollup ? "checked" : ""}/> Include parent tags</label>
      <label title="Tags about names, print cycles, errata and trivia, plus tags you hid"><input type="checkbox" id="tags-hidden" ${opts.showHidden ? "checked" : ""}/> Show hidden tags</label>
      <input id="tags-filter" placeholder="Filter tags or cards" value="${esc(opts.filter)}" />
    </div>
    <p class="muted small">${data.tags.length} tags about what these ${data.total_copies} cards do. Click a tag to see its cards.
      Tags come from the community project <a href="https://tagger.scryfall.com" target="_blank" rel="noopener">Scryfall Tagger</a>
      and can change daily.</p>
    <div id="tag-list"></div>
    ${data.untagged.length ? `<details class="small"><summary>${data.untagged.length} card(s) without visible tags</summary><p>${data.untagged.map((c) => esc(c.name)).join(", ")}</p></details>` : ""}
    <details id="manage-hidden" class="panel small">
      <summary><strong>Hidden tags</strong>: which tag families are hidden, and your own choices</summary>
      <div id="hidden-list"><p class="muted">Loading...</p></div>
    </details>`;

  panel.querySelector("#tags-boards").addEventListener("change", (e) => ((opts.boards = e.target.value), refetch()));
  panel.querySelector("#tags-rollup").addEventListener("change", (e) => ((opts.rollup = e.target.checked), refetch()));
  panel.querySelector("#tags-hidden").addEventListener("change", (e) => ((opts.showHidden = e.target.checked), refetch()));
  panel.querySelector("#tags-filter").addEventListener("input", (e) => {
    opts.filter = e.target.value;
    draw();
  });
  panel.querySelector("#tag-list").addEventListener("click", async (e) => {
    const btn = e.target.closest(".tag-toggle");
    if (!btn) return;
    e.preventDefault(); // don't open/close the <details>
    const tagId = btn.closest("[data-tag]").dataset.tag;
    try {
      const t = await setVisibility(tagId, btn.dataset.hide === "true");
      toast(t.hidden ? `Hid "${t.label}" (undo under Hidden tags)` : `"${t.label}" is shown again`);
      refetch();
    } catch (err) {
      toast(err.message, "error");
    }
  });
  panel.querySelector("#manage-hidden").addEventListener("toggle", (e) => e.target.open && renderHiddenList(panel, refetch), { once: true });
  draw();
}

async function renderHiddenList(panel, refetch) {
  const box = panel.querySelector("#hidden-list");
  let items;
  try {
    items = await api("/api/tags/visibility");
  } catch (e) {
    box.innerHTML = `<p class="error">${esc(e.message)}</p>`;
    return;
  }
  const action = (t) => {
    const buttons = [];
    if (t.hidden) buttons.push(`<button class="secondary" data-set="false">Show</button>`);
    else buttons.push(`<button class="secondary" data-set="true">Hide</button>`);
    if (t.choice) buttons.push(`<button class="secondary" data-set="reset" title="Back to the default">Reset</button>`);
    return buttons.join(" ");
  };
  box.innerHTML = `
    <p class="muted">Scryfall doesn't mark which tags are about gameplay, so RhysticDB hides these families by default.
      A tag also counts as hidden when all its parent tags are hidden. Your choices are saved by tag id and survive tag updates.</p>
    <table class="data hidden-table">
      <thead><tr><th>Tag</th><th>Status</th><th>Tags hidden</th><th></th></tr></thead>
      <tbody>${items
        .map(
          (t) => `<tr data-tag="${esc(t.id)}">
            <td><a href="${esc(t.uri || "#")}" target="_blank" rel="noopener" title="${esc(plain(t.description))}">${esc(t.label)}</a></td>
            <td>${t.hidden ? "Hidden" : "Shown"}${t.reason ? `<span class="muted">: ${esc(t.reason.replace(/^hidden /, ""))}</span>` : ""}</td>
            <td>${t.hides}</td>
            <td>${action(t)}</td>
          </tr>`,
        )
        .join("")}</tbody>
    </table>`;
  box.querySelector("tbody").addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-set]");
    if (!btn) return;
    const tagId = btn.closest("[data-tag]").dataset.tag;
    const value = btn.dataset.set === "reset" ? null : btn.dataset.set === "true";
    try {
      await setVisibility(tagId, value);
      await refetch();
      const details = panel.querySelector("#manage-hidden");
      details.open = true;
      renderHiddenList(panel, refetch);
    } catch (err) {
      toast(err.message, "error");
    }
  });
}
