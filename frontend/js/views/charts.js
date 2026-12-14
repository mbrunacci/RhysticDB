// Mana curve chart (stacked bars, split by creatures/other, colour or card type), stat tiles,
// a card type breakdown and the coloured mana symbols. Plain SVG, no library.
import { esc, manaSymbol } from "../ui.js";

const PIP_NAMES = { W: "White", U: "Blue", B: "Black", R: "Red", G: "Green", C: "Colorless" };
const BUCKETS = ["0", "1", "2", "3", "4", "5", "6", "7+"];
const CARD_TYPES = ["Creature", "Planeswalker", "Battle", "Instant", "Sorcery", "Artifact", "Enchantment", "Kindred", "Land"];

// How the bars can be split. Each series has a key, a label and a colour. Colours keep their
// meaning (blue is always blue mana); type colours follow the chart palette in a fixed order.
const SPLITS = {
  kind: {
    label: "Creatures and other spells",
    series: [
      ["creature", "Creatures", "#338ced"],
      ["other", "Other spells", "#e76624"],
    ],
    of: (c) => (front(c).includes("Creature") ? "creature" : "other"),
  },
  color: {
    label: "Colour",
    series: [
      ["W", "White", "#e8dcae"],
      ["U", "Blue", "#338ced"],
      ["B", "Black", "#8e7fae"],
      ["R", "Red", "#e5534b"],
      ["G", "Green", "#3fb950"],
      ["M", "Multicolor", "#d4a72c"],
      ["C", "Colorless", "#9aa0a6"],
    ],
    of: (c) => ((c.colors || []).length > 1 ? "M" : (c.colors || [])[0] || "C"),
  },
  type: {
    label: "Card type",
    series: [
      ["Creature", "Creature", "#338ced"],
      ["Planeswalker", "Planeswalker", "#e76624"],
      ["Battle", "Battle", "#c2a14f"],
      ["Instant", "Instant", "#00b894"],
      ["Sorcery", "Sorcery", "#ee7fac"],
      ["Artifact", "Artifact", "#9aa0a6"],
      ["Enchantment", "Enchantment", "#8e7fae"],
      ["Other", "Other", "#5c6370"],
    ],
    // A card counts once, as its first type in this order (an artifact creature is a creature).
    of: (c) => ["Creature", "Planeswalker", "Battle", "Instant", "Sorcery", "Artifact", "Enchantment"].find((t) => front(c).includes(t)) || "Other",
  },
};

let split = localStorage.getItem("curve-split") in SPLITS ? localStorage.getItem("curve-split") : "kind";

const front = (c) => (c.type_line || "").split(" // ")[0];
const isLand = (c) => front(c).includes("Land");

// Rect with only the top corners rounded, so bars stay square on the baseline.
function topRounded(x, y, w, h, r) {
  r = Math.min(r, h, w / 2);
  return `M${x},${y + h} V${y + r} Q${x},${y} ${x + r},${y} H${x + w - r} Q${x + w},${y} ${x + w},${y + r} V${y + h} Z`;
}

/** Main deck spells per mana value, split by the chosen series. */
function curveData(cards) {
  const s = SPLITS[split];
  const rows = BUCKETS.map((mv) => ({ mv, counts: Object.fromEntries(s.series.map(([k]) => [k, 0])) }));
  for (const c of cards) {
    if (isLand(c)) continue;
    rows[Math.min(Math.floor(c.cmc || 0), 7)].counts[s.of(c)] += c.quantity;
  }
  const used = s.series.filter(([k]) => rows.some((r) => r.counts[k])); // series in this deck
  return { rows, used };
}

function chartSvg(rows, used) {
  const totals = rows.map((r) => used.reduce((t, [k]) => t + r.counts[k], 0));
  const max = Math.max(4, ...totals);
  const step = max <= 8 ? 2 : max <= 20 ? 5 : 10;
  const top = Math.ceil(max / step) * step;
  const W = 560, H = 250, L = 34, R = 8, T = 22, B = 42;
  const plotW = W - L - R, plotH = H - T - B;
  const band = plotW / rows.length, barW = Math.min(44, band * 0.62);
  const y = (v) => T + plotH - (v / top) * plotH;

  let out = "";
  for (let v = 0; v <= top; v += step) {
    out += `<line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}" class="grid"/><text x="${L - 6}" y="${y(v) + 4}" class="tick" text-anchor="end">${v}</text>`;
  }
  rows.forEach((r, i) => {
    const x = L + band * i + (band - barW) / 2;
    const parts = used.filter(([k]) => r.counts[k]);
    let base = y(0);
    parts.forEach(([k, , color], j) => {
      const h = y(0) - y(r.counts[k]);
      const gap = j ? 2 : 0; // 2px surface gap between stacked fills
      const last = j === parts.length - 1;
      base -= gap;
      out += last
        ? `<path d="${topRounded(x, base - h, barW, h, 4)}" fill="${color}"/>`
        : `<rect x="${x}" y="${base - h}" width="${barW}" height="${h}" fill="${color}"/>`;
      base -= h;
    });
    if (totals[i]) out += `<text x="${x + barW / 2}" y="${base - 6}" class="value" text-anchor="middle">${totals[i]}</text>`;
    out += `<text x="${x + barW / 2}" y="${H - B + 18}" class="tick" text-anchor="middle">${r.mv}</text>`;
    out += `<rect x="${L + band * i}" y="${T}" width="${band}" height="${plotH}" class="hit" data-i="${i}"/>`; // hover target
  });
  return `<svg viewBox="0 0 ${W} ${H}" class="curve" role="img" aria-label="Mana curve bar chart">
      ${out}<text x="${L + plotW / 2}" y="${H - 2}" class="tick" text-anchor="middle">mana value</text></svg>`;
}

/** Every card type on the front face (an artifact creature counts for both), plus the most
 * common creature types. */
function typeBreakdownHtml(cards) {
  const counts = Object.fromEntries(CARD_TYPES.map((t) => [t, 0]));
  const subtypes = new Map();
  let legendary = 0;
  for (const c of cards) {
    const [types, subs = ""] = front(c).split(" — ");
    for (const t of CARD_TYPES) if (types.includes(t) || (t === "Kindred" && types.includes("Tribal"))) counts[t] += c.quantity;
    if (types.includes("Legendary")) legendary += c.quantity;
    if (types.includes("Creature")) for (const s of subs.split(" ").filter(Boolean)) subtypes.set(s, (subtypes.get(s) || 0) + c.quantity);
  }
  const total = cards.reduce((t, c) => t + c.quantity, 0);
  const rows = CARD_TYPES.filter((t) => counts[t]);
  const width = Math.max(...rows.map((t) => counts[t]), 1);
  const bars = rows
    .map((t) => `<div class="type-row"><span>${t}</span><span class="type-bar"><i style="width:${(counts[t] / width) * 100}%"></i></span><strong>${counts[t]}</strong><span class="muted">${Math.round((counts[t] / total) * 100)}%</span></div>`)
    .join("");
  const tribes = [...subtypes].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).slice(0, 8);
  return `
    <h3>Card types <span class="muted small">(main deck, lands included)</span></h3>
    <div class="type-rows">${bars}</div>
    <p class="muted small">A card with two types counts for both, so the rows can add up to more than ${total}.${legendary ? ` ${legendary} legendary.` : ""}</p>
    ${tribes.length ? `<p class="small">Creature types: ${tribes.map(([s, n]) => `${esc(s)} <strong>${n}</strong>`).join(" · ")}</p>` : ""}`;
}

export function statsHtml(d) {
  const stats = d.stats;
  const main = d.cards.filter((c) => c.board === "main");
  const { rows, used } = curveData(main);
  const pips = Object.entries(stats.pips);
  const pipTotal = pips.reduce((s, [, n]) => s + n, 0);
  const tiles = [
    ["Nonland cards", stats.nonlands],
    ["Lands", stats.lands],
    ["Average mana value", stats.average_mv ?? "n/a"],
  ];
  const table = rows
    .map((r) => `<tr><td>${r.mv}</td>${used.map(([k]) => `<td>${r.counts[k]}</td>`).join("")}<td>${used.reduce((t, [k]) => t + r.counts[k], 0)}</td></tr>`)
    .join("");
  const options = Object.entries(SPLITS).map(([k, v]) => `<option value="${k}" ${k === split ? "selected" : ""}>${v.label}</option>`).join("");

  return `
    <section class="viz-root panel">
      <div class="tiles">${tiles.map(([k, v]) => `<div class="tile-stat"><div class="tile-value">${esc(v)}</div><div class="tile-label">${k}</div></div>`).join("")}</div>
      <div class="chart-head">
        <h3>Mana curve <span class="muted small">(main deck, lands excluded)</span></h3>
        <label class="small">Split by <select id="curve-split">${options}</select></label>
      </div>
      <div class="legend">${used.map(([, label, color]) => `<span><i class="sw" style="background:${color}"></i>${label}</span>`).join("")}</div>
      <div class="chart-wrap">
        ${chartSvg(rows, used)}
        <div class="chart-tip" hidden></div>
      </div>
      <details class="small"><summary>Show as table</summary>
        <table class="data"><thead><tr><th>Mana value</th>${used.map(([, label]) => `<th>${label}</th>`).join("")}<th>Total</th></tr></thead><tbody>${table}</tbody></table>
      </details>
      ${main.length ? typeBreakdownHtml(main) : ""}
      <h3>Colored mana symbols</h3>
      ${pipTotal
        ? `<div class="pips">${pips.map(([c, n]) => `<span class="pip" title="${PIP_NAMES[c]}">${manaSymbol(c, "big")}<strong>${n}</strong> <span class="muted">${PIP_NAMES[c]}, ${Math.round((n / pipTotal) * 100)}%</span></span>`).join("")}</div>
           <p class="muted small">Counted from mana costs (hybrid symbols count for both colors). Useful for picking your land split.</p>`
        : `<p class="muted">No colored mana symbols in the main deck.</p>`}
    </section>`;
}

export function bindStats(root, d, rerender) {
  root.querySelector("#curve-split")?.addEventListener("change", (e) => {
    split = e.target.value;
    localStorage.setItem("curve-split", split);
    rerender();
  });
  const svg = root.querySelector("svg.curve");
  const tip = root.querySelector(".chart-tip");
  if (!svg) return;
  const { rows, used } = curveData(d.cards.filter((c) => c.board === "main"));
  svg.addEventListener("mousemove", (e) => {
    const hit = e.target.closest(".hit");
    if (!hit) return (tip.hidden = true);
    const r = rows[Number(hit.dataset.i)];
    const lines = used.filter(([k]) => r.counts[k]).map(([k, label, color]) => `<i class="sw" style="background:${color}"></i>${label} ${r.counts[k]}`);
    tip.innerHTML = `<strong>Mana value ${r.mv}</strong><br>${lines.join("<br>") || "No cards"}`;
    const box = svg.parentElement.getBoundingClientRect();
    tip.style.left = `${Math.min(e.clientX - box.left + 12, box.width - 150)}px`;
    tip.style.top = `${e.clientY - box.top - 10}px`;
    tip.hidden = false;
  });
  svg.addEventListener("mouseleave", () => (tip.hidden = true));
}
