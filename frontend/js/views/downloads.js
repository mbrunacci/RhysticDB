// The Downloads page: what data is on this computer, and buttons to fetch more. Downloads run in
// the background on the server (one at a time), so leaving the page doesn't stop them.
import { api } from "../api.js";
import { esc, toast } from "../ui.js";

const POLL_MS = 1000; // while something runs
const IDLE_MS = 10000; // otherwise: notices downloads started in another tab
const RECENT_DAYS = [30, 90, 180, 365];

const num = (n) => (n ?? 0).toLocaleString();
const day = (iso) => (iso ? new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" }) : "?");

function size(bytes) {
  if (!bytes) return "0 MB";
  if (bytes >= 1e9) return `${(bytes / 1e9).toFixed(1)} GB`;
  return bytes >= 1e6 ? `${Math.round(bytes / 1e6)} MB` : `${Math.max(1, Math.round(bytes / 1e3))} KB`;
}

function ago(iso) {
  const days = Math.floor((Date.now() - new Date(iso)) / 86400000);
  return days < 1 ? "today" : days === 1 ? "yesterday" : `${days} days ago`;
}

const plural = (n, word) => `${num(n)} ${word}${n === 1 ? "" : "s"}`;
const active = (j) => j.status === "running" || j.status === "queued";

export async function renderDownloads(root) {
  let status;
  let updates = null; // what Scryfall offers now; null while unknown
  let jobs = [];
  let loaded = false; // the job list was fetched at least once
  let storage = null;
  let days = 90;
  let older = false;
  let timer = null;
  let gone = false; // the user left the page
  const openLogs = new Set(); // jobs whose log is unfolded, kept over redraws

  root.innerHTML = `
    <div class="row toolbar dl-head"><h2>Downloads</h2>
      <button id="dl-update" title="Refresh the Scryfall data and recent tournaments you already have">Update what I have</button>
      <button id="dl-check" class="secondary">Check for updates</button></div>
    <p class="muted">The data on this computer. Downloads run one after another in the background: you can keep using the app or leave this page, but keep the server running.</p>
    <div id="dl-jobs" aria-live="polite"></div>
    <div id="dl-body"><p class="muted">Loading...</p></div>`;
  const $ = (id) => root.querySelector(id);

  // Buttons ------------------------------------------------------------------

  const jobFor = (key) => jobs.find((j) => j.key === key && active(j));

  function button(key, label, request, { primary = false, disabled = "" } = {}) {
    const job = jobFor(key);
    if (job) return `<button class="secondary" disabled>${job.status === "running" ? "Running..." : "Waiting..."}</button>`;
    return `<button class="${primary ? "" : "secondary"}" data-start="${esc(JSON.stringify(request))}" ${disabled ? `disabled title="${esc(disabled)}"` : ""}>${esc(label)}</button>`;
  }

  // Sections -----------------------------------------------------------------

  function scryfallRow(s, noCards) {
    const remote = updates?.[s.item];
    const newer = s.count && remote?.updated_at && remote.updated_at !== s.source_updated_at;
    let state = `<span class="badge plain">Not downloaded</span>`;
    if (newer) state = `<span class="badge plain dl-new">Update available</span>`;
    else if (s.count) state = `<span class="badge plain dl-ok">${remote ? "Up to date" : "Downloaded"}</span>`;
    const facts = s.count
      ? `${num(s.count)} ${s.item === "oracle_cards" ? "cards" : s.item === "oracle_tags" ? "tags" : "printings"}, Scryfall data from ${day(s.source_updated_at)} (${ago(s.source_updated_at)})`
      : remote?.bytes
        ? `${size(remote.bytes)} download`
        : "";
    const label = !s.count ? "Download" : newer ? "Update" : "Download again";
    const disabled = noCards && s.item !== "oracle_cards" ? "Download the cards first" : "";
    return `<div class="dl-row">
      <div><strong>${esc(s.name)}</strong> ${state}<br /><span class="muted small">${esc(s.about)}</span>
        ${facts ? `<br /><span class="small">${esc(facts)}</span>` : ""}</div>
      ${button(`scryfall:${s.item}`, label, { action: "scryfall", item: s.item }, { primary: !s.count || newer, disabled })}</div>`;
  }

  function sourceCell(f, source, noCards) {
    const isArchive = source === "archive";
    if (!f[isArchive ? "in_archive" : "in_recent"]) return `<td class="left muted">Not available</td>`;
    const d = f[source];
    const facts = d
      ? `${plural(d.lists, "decklist")}<br /><span class="muted small">${plural(d.events, "event")}, ${day(d.first)} to ${day(d.last)}</span>`
      : `<span class="muted">Not downloaded</span>`;
    let disabled = noCards ? "Download the cards first" : "";
    if (isArchive && !status.git) disabled = "Needs git, which isn't installed";
    if (!isArchive && !status.topdeck_key) disabled = "Needs a TopDeck.gg key (see below)";
    const label = d ? (isArchive ? "Import again" : "Update") : "Download";
    const request = isArchive ? { action: "archive", format: f.format, older } : { action: "recent", format: f.format, days };
    return `<td class="left">${facts}<div>${button(`${source}:${f.format}`, isArchive && d && older ? "Add older results" : label, request, { primary: !d, disabled })}</div></td>`;
  }

  function archetypeCell(f) {
    if (!f.lists) return `<td class="left muted">-</td>`;
    const a = f.archetypes;
    const facts = a
      ? `<a href="#/meta/${esc(f.format)}">${plural(a.count, "archetype")}</a><br /><span class="muted small">${f.archetypes_outdated ? "older than the decklists" : `found ${day(a.built_at)}`}</span>`
      : `<span class="muted">None found yet</span>`;
    return `<td class="left">${facts}<div>${button(`archetypes:${f.format}`, a ? "Find again" : "Find archetypes", { action: "archetypes", format: f.format }, { primary: !a || f.archetypes_outdated })}</div></td>`;
  }

  function drawBody() {
    const busyWithCards = Boolean(jobFor("scryfall:oracle_cards"));
    const noCards = !status.scryfall[0].count && !busyWithCards;
    const focused = root.contains(document.activeElement) ? document.activeElement.id : "";
    $("#dl-body").innerHTML = `
      <section class="panel"><h3>Cards (Scryfall)</h3>
        <p class="muted small">Scryfall makes new files once a day. Prices change daily; the rest matters mostly after a new set.</p>
        ${status.scryfall.map((s) => scryfallRow(s, noCards)).join("")}
      </section>

      <section class="panel"><h3>Tournament decklists</h3>
        <p class="muted small"><strong>Archive</strong>: tens of thousands of decklists from MTGO, melee.gg and TopDeck, July 2024 to June 2025. It no longer changes, so once is enough.
          For private analysis on this computer only: please don't republish it.<br />
          <strong>Recent</strong>: the newest tournaments from TopDeck.gg. Few players share their lists there, so expect dozens rather than thousands.</p>
        ${status.topdeck_key ? "" : `<div class="banner">Recent tournaments need a free <a href="https://topdeck.gg/developers" target="_blank" rel="noopener">TopDeck.gg API key</a>: copy <code>.env.example</code> to <code>backend/.env</code>, put the key in it and reload this page.</div>`}
        ${status.git ? "" : `<div class="banner">The archive is downloaded with <a href="https://git-scm.com/downloads" target="_blank" rel="noopener">git</a>, which isn't installed on this computer.</div>`}
        <div class="row small dl-options">
          <label>Recent: last <select id="dl-days">${RECENT_DAYS.map((n) => `<option value="${n}" ${n === days ? "selected" : ""}>${n} days</option>`).join("")}</select></label>
          <label title="MTGO results from January 2020 to June 2024. Several times more data, and a much older metagame."><input type="checkbox" id="dl-older" ${older ? "checked" : ""} /> Archive: also older MTGO results (2020 to June 2024, much bigger)</label>
        </div>
        <div class="dl-scroll"><table class="data wide dl-table"><thead><tr><th class="left">Format</th><th class="left">Archive</th><th class="left">Recent</th><th class="left">Archetypes</th></tr></thead>
          <tbody>${status.formats
            .map((f) => `<tr><td class="left"><strong>${esc(f.name)}</strong></td>${sourceCell(f, "archive", noCards)}${sourceCell(f, "recent", noCards)}${archetypeCell(f)}</tr>`)
            .join("")}</tbody></table></div>
        <p class="muted small credit">Archive: <a href="https://github.com/Badaro/MTGODecklistCache" target="_blank" rel="noopener">MTGODecklistCache</a>. Recent: Data provided by <a href="https://topdeck.gg" target="_blank" rel="noopener">TopDeck.gg</a>.</p>
      </section>

      <section class="panel"><h3>Disk space</h3><div id="dl-storage"></div></section>`;
    drawStorage();
    if (focused) document.getElementById(focused)?.focus();
  }

  function drawStorage() {
    const box = $("#dl-storage");
    if (!box) return;
    box.innerHTML = storage
      ? `<table class="data"><tbody>
          <tr><td class="left">Database (your decks, cards, tournaments)</td><td>${size(storage.database)}</td></tr>
          <tr><td class="left">Scryfall files</td><td>${size(storage.scryfall)}</td></tr>
          <tr><td class="left">Tournament archive files</td><td>${size(storage.archive)}</td></tr>
          <tr><td class="left"><strong>Total</strong></td><td><strong>${size(storage.database + storage.scryfall + storage.archive)}</strong></td></tr>
          <tr><td class="left muted">Free on this disk</td><td class="muted">${size(storage.free)}</td></tr></tbody></table>
        <p class="muted small">Everything is in <code>${esc(storage.folder)}</code>. Your decks are in <code>rhysticdb.sqlite</code> there: copy that file while the server is stopped to back them up.</p>`
      : `<p class="muted">Measuring...</p>`;
  }

  // Jobs ---------------------------------------------------------------------

  const JOB_LABEL = { running: "Running", queued: "Waiting", done: "Done", failed: "Failed", cancelled: "Cancelled" };

  function drawJobs() {
    const box = $("#dl-jobs");
    const shown = [...jobs.filter(active), ...jobs.filter((j) => !active(j)).slice(-5).reverse()];
    box.innerHTML = shown.length
      ? `<section class="panel"><h3>Activity</h3>${shown
          .map((j) => {
            const running = j.status === "running";
            const detail = running
              ? `Step ${j.step} of ${j.steps.length}: ${j.steps[j.step - 1]}`
              : j.note || (j.status === "queued" ? "Starts when the one before it is finished" : "");
            const bar = running
              ? `<progress ${j.progress == null ? "" : `value="${j.progress}"`} max="1" aria-label="${esc(j.title)}"></progress><div class="muted small dl-line">${esc(j.line || "Starting...")}</div>`
              : "";
            return `<div class="dl-job ${j.status}"><div class="row"><strong>${esc(j.title)}</strong> <span class="badge plain dl-${j.status}">${JOB_LABEL[j.status]}</span>
                <span class="small muted">${esc(detail)}</span>
                ${active(j) ? `<button class="secondary dl-cancel" data-cancel="${j.id}">Cancel</button>` : ""}</div>${bar}
              ${j.log.length ? `<details data-log="${j.id}" ${openLogs.has(j.id) ? "open" : ""}><summary class="small muted">Details</summary><pre class="dl-log">${esc(j.log.join("\n"))}</pre></details>` : ""}</div>`;
          })
          .join("")}</section>`
      : "";
    box.querySelectorAll("details[open] .dl-log").forEach((el) => (el.scrollTop = el.scrollHeight));
  }

  async function loadStatus() {
    status = await api("/api/downloads");
    if (gone) return;
    drawBody();
    api("/api/downloads/storage").then((s) => {
      storage = s;
      if (!gone) drawStorage();
    }, () => {});
  }

  async function poll() {
    clearTimeout(timer);
    const first = !loaded;
    const before = new Map(jobs.map((j) => [j.id, j.status]));
    try {
      jobs = await api("/api/downloads/jobs");
    } catch {
      if (!gone) timer = setTimeout(poll, IDLE_MS); // the server may be restarting
      return;
    }
    if (gone) return;
    loaded = true;
    drawJobs();
    const changed = jobs.filter((j) => before.get(j.id) !== j.status);
    if (!first && changed.some((j) => !active(j))) {
      await loadStatus().catch((e) => toast(e.message, "error"));
      window.dispatchEvent(new CustomEvent("data-changed")); // e.g. the "no cards yet" banner
    } else if (changed.length && status) drawBody();
    clearTimeout(timer); // a click may have started its own round meanwhile
    if (!gone) timer = setTimeout(poll, jobs.some(active) ? POLL_MS : IDLE_MS);
  }

  async function checkUpdates(refresh) {
    try {
      updates = await api(`/api/downloads/updates${refresh ? "?refresh=true" : ""}`);
      if (gone || !status) return;
      drawBody();
      if (refresh) {
        const newer = status.scryfall.filter((s) => s.count && updates[s.item] && updates[s.item].updated_at !== s.source_updated_at);
        toast(newer.length ? `Newer on Scryfall: ${newer.map((s) => s.name.toLowerCase()).join(", ")}` : "Your Scryfall data is up to date");
      }
    } catch (e) {
      if (refresh) toast(e.message, "error"); // offline is fine when nobody asked
    }
  }

  async function start(request) {
    try {
      await api("/api/downloads/jobs", { method: "POST", body: request });
      await poll();
    } catch (e) {
      toast(e.message, "error");
    }
  }

  // Events -------------------------------------------------------------------

  const onClick = async (e) => {
    const btn = e.target.closest("button");
    if (!btn) return;
    if (btn.id === "dl-update") return start({ action: "update", days });
    if (btn.id === "dl-check") return checkUpdates(true);
    if (btn.dataset.start) {
      btn.disabled = true;
      await start(JSON.parse(btn.dataset.start));
      btn.disabled = false;
    } else if (btn.dataset.cancel) {
      btn.disabled = true;
      await api(`/api/downloads/jobs/${btn.dataset.cancel}`, { method: "DELETE" }).catch((err) => toast(err.message, "error"));
      await poll();
    }
  };
  const onChange = (e) => {
    if (e.target.id === "dl-days") days = Number(e.target.value);
    else if (e.target.id === "dl-older") older = e.target.checked;
    else return;
    drawBody();
  };
  // "toggle" doesn't bubble, so listen while it is captured.
  const onToggle = (e) => {
    const id = Number(e.target.dataset?.log);
    if (id) openLogs[e.target.open ? "add" : "delete"](id);
  };
  root.addEventListener("click", onClick);
  root.addEventListener("change", onChange);
  root.addEventListener("toggle", onToggle, true);

  try {
    await loadStatus();
    poll();
    checkUpdates(false);
  } catch (e) {
    $("#dl-body").innerHTML = `<p class="error">${esc(e.message)}</p>`;
  }
  return () => {
    gone = true;
    clearTimeout(timer);
    root.removeEventListener("click", onClick);
    root.removeEventListener("change", onChange);
    root.removeEventListener("toggle", onToggle, true);
  };
}
