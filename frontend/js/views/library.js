// Deck library / cube library: list, create (optionally from a pasted list), delete.
import { api } from "../api.js";
import { formatName, formatOptions, refreshActive, setActive, state } from "../state.js";
import { esc, toast } from "../ui.js";

export async function renderLibrary(root, kind) {
  const label = kind === "deck" ? "Deck" : "Cube";
  root.innerHTML = `
    <div class="title-row">
      <h1>${label}s</h1>
      <span class="spacer"></span>
      <button id="new-btn">New ${label.toLowerCase()}</button>
    </div>
    <form id="new-form" class="panel" hidden>
      <div class="row">
        <input name="name" required maxlength="200" placeholder="${label} name" />
        <select name="format" title="Cards must be legal in this format">${formatOptions(null)}</select>
        <label><input type="checkbox" name="uc" checked /> Under construction</label>
      </div>
      <textarea name="list" rows="8" placeholder="Optional: paste a list (MTGO, Arena, Moxfield and plain '4 Lightning Bolt' lines all work)"></textarea>
      <div class="row">
        <button>Create</button>
        <button type="button" id="cancel-new" class="secondary">Cancel</button>
      </div>
    </form>
    <div id="list"><p class="muted">Loading...</p></div>`;

  const $ = (sel) => root.querySelector(sel);
  const form = $("#new-form");

  async function load() {
    let items;
    try {
      items = await api(`/api/collections?kind=${kind}`);
    } catch (e) {
      $("#list").innerHTML = `<p class="error">${esc(e.message)}</p>`;
      return;
    }
    if (!items.length) {
      $("#list").innerHTML = `<p class="muted">No ${label.toLowerCase()}s yet. Create one to get started.</p>`;
      return;
    }
    $("#list").innerHTML = `
      <table class="library">
        <thead><tr><th>Name</th><th>Format</th><th>Cards</th><th>Status</th><th>Updated</th><th></th></tr></thead>
        <tbody>${items.map(row).join("")}</tbody>
      </table>`;
  }

  function row(c) {
    const cards = kind === "deck" ? `${c.main_count} + ${c.side_count} SB` : `${c.main_count}`;
    const status = [
      c.active ? `<span class="badge active">Active</span>` : "",
      c.under_construction ? `<span class="badge uc">Under construction</span>` : "",
    ].join(" ");
    return `
      <tr data-id="${c.id}" data-name="${esc(c.name)}">
        <td><a href="#/c/${c.id}">${esc(c.name)}</a></td>
        <td>${c.format ? esc(formatName(c.format)) : `<span class="muted">none</span>`}</td>
        <td>${cards}</td>
        <td>${status}</td>
        <td class="muted">${esc(c.updated_at.slice(0, 10))}</td>
        <td class="actions">
          ${c.active ? "" : `<button data-act="build" class="secondary" title="Make this the target for adding cards from search">Build</button>`}
          <button data-act="duplicate" class="secondary" title="Copy with all cards">Duplicate</button>
          <button data-act="delete" class="danger">Delete</button>
        </td>
      </tr>`;
  }

  $("#new-btn").addEventListener("click", () => {
    form.hidden = !form.hidden;
    if (!form.hidden) form.name.focus();
  });
  $("#cancel-new").addEventListener("click", () => (form.hidden = true));

  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const body = {
      kind,
      name: form.name.value.trim(),
      format: form.format.value || null,
      under_construction: form.uc.checked,
      list: form.list.value,
    };
    try {
      const created = await api("/api/collections", { method: "POST", body });
      state.pendingReport = created.import_report;
      await refreshActive();
      location.hash = `#/c/${created.id}`;
    } catch (err) {
      toast(err.message, "error");
    }
  });

  $("#list").addEventListener("click", async (e) => {
    const btn = e.target.closest("button[data-act]");
    if (!btn) return;
    const tr = btn.closest("tr");
    const id = Number(tr.dataset.id);
    try {
      if (btn.dataset.act === "build") {
        setActive(await api("/api/active", { method: "PUT", body: { collection_id: id } }));
        toast(`Now building ${tr.dataset.name}. Use Search to add cards.`);
      } else if (btn.dataset.act === "duplicate") {
        const copy = await api(`/api/collections/${id}/duplicate`, { method: "POST", body: {} });
        toast(`Created ${copy.name}`);
      } else if (btn.dataset.act === "delete") {
        if (!confirm(`Delete "${tr.dataset.name}"? This cannot be undone.`)) return;
        await api(`/api/collections/${id}`, { method: "DELETE" });
        await refreshActive();
        toast(`Deleted ${tr.dataset.name}`);
      }
      load();
    } catch (err) {
      toast(err.message, "error");
    }
  });

  window.addEventListener("building-changed", load);
  await load();
  return () => window.removeEventListener("building-changed", load);
}
