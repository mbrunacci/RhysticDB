const $ = (id) => document.getElementById(id);
const FORMATS = ["standard", "pioneer", "modern", "legacy", "vintage", "pauper", "commander"];

async function api(path) {
  const res = await fetch(path);
  const body = await res.json();
  if (!res.ok) throw new Error(body.detail || res.statusText);
  return body;
}

function escapeHtml(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function renderCard(c) {
  const legal = FORMATS.map((f) => {
    const ok = c.legalities[f] === "legal";
    return `<span class="${ok ? "legal-yes" : ""}">${f}: ${escapeHtml(c.legalities[f] ?? "?")}</span>`;
  }).join("");
  $("card").innerHTML = `
    <div class="card">
      ${c.image ? `<img src="${escapeHtml(c.image)}" alt="${escapeHtml(c.name)}" />` : ""}
      <div>
        <h2>${escapeHtml(c.name)} <small>${escapeHtml(c.mana_cost)}</small></h2>
        <p><strong>${escapeHtml(c.type_line)}</strong> (MV ${c.cmc})</p>
        <pre>${escapeHtml(c.oracle_text)}</pre>
        <p>Keywords: ${escapeHtml(c.keywords.join(", ") || "none")}</p>
        <p>${escapeHtml(c.set_name)} (${escapeHtml(c.rarity)}), illustrated by ${escapeHtml(c.artist)}</p>
        <div class="legal">${legal}</div>
        <p><a href="${escapeHtml(c.scryfall_uri)}" target="_blank" rel="noopener">View on Scryfall</a></p>
      </div>
    </div>`;
  $("results").innerHTML = "";
}

async function run(fn) {
  $("status").textContent = "Loading...";
  try { await fn(); $("status").textContent = ""; }
  catch (e) { $("status").textContent = `Error: ${e.message}`; }
}

$("lookup").addEventListener("submit", (e) => {
  e.preventDefault();
  const name = $("name").value.trim();
  if (name) run(async () => renderCard(await api(`/api/cards/named?name=${encodeURIComponent(name)}`)));
});

$("random").addEventListener("click", () => run(async () => renderCard(await api("/api/cards/random"))));

$("search").addEventListener("submit", (e) => {
  e.preventDefault();
  const q = $("query").value.trim();
  if (!q) return;
  run(async () => {
    const data = await api(`/api/cards/search?q=${encodeURIComponent(q)}`);
    $("card").innerHTML = `<p>${data.total_cards} cards found${data.has_more ? " (showing first page)" : ""}.</p>`;
    $("results").innerHTML = "";
    data.cards.forEach((c) => {
      const img = document.createElement("img");
      img.src = c.image; img.alt = c.name; img.title = c.name;
      img.onclick = () => renderCard(c);
      $("results").appendChild(img);
    });
  });
});

// Debounced autocomplete (Scryfall asks us to be gentle).
let timer;
$("name").addEventListener("input", () => {
  clearTimeout(timer);
  const q = $("name").value.trim();
  if (q.length < 2) return;
  timer = setTimeout(async () => {
    try {
      const names = await api(`/api/cards/autocomplete?q=${encodeURIComponent(q)}`);
      $("suggestions").innerHTML = names.map((n) => `<option value="${escapeHtml(n)}">`).join("");
    } catch { /* ignore */ }
  }, 300);
});
