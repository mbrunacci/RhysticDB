// Mana curve chart (stacked bars: creatures / other spells) and stat tiles.
// Plain SVG, no library. Colors validated for the dark surface (see style.css .viz-root).
import { esc } from "../ui.js";

const PIP_NAMES = { W: "White", U: "Blue", B: "Black", R: "Red", G: "Green", C: "Colorless" };

// Rect with only the top corners rounded, so bars stay square on the baseline.
function topRounded(x, y, w, h, r) {
  r = Math.min(r, h, w / 2);
  return `M${x},${y + h} V${y + r} Q${x},${y} ${x + r},${y} H${x + w - r} Q${x + w},${y} ${x + w},${y + r} V${y + h} Z`;
}

export function statsHtml(stats) {
  const curve = stats.curve;
  const totals = curve.map((b) => b.creature + b.other);
  const max = Math.max(4, ...totals);
  const step = max <= 8 ? 2 : max <= 20 ? 5 : 10;
  const top = Math.ceil(max / step) * step;
  const W = 560, H = 250, L = 34, R = 8, T = 22, B = 42;
  const plotW = W - L - R, plotH = H - T - B;
  const band = plotW / curve.length, barW = Math.min(44, band * 0.62);
  const y = (v) => T + plotH - (v / top) * plotH;

  let grid = "";
  for (let v = 0; v <= top; v += step) {
    grid += `<line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}" class="grid"/><text x="${L - 6}" y="${y(v) + 4}" class="tick" text-anchor="end">${v}</text>`;
  }
  let bars = "";
  curve.forEach((b, i) => {
    const x = L + band * i + (band - barW) / 2;
    const base = y(0);
    const cH = base - y(b.creature);
    const oH = base - y(b.other);
    const gap = b.creature && b.other ? 2 : 0; // 2px surface gap between stacked fills
    const creatureTop = !b.other;
    if (b.creature) {
      bars += creatureTop
        ? `<path d="${topRounded(x, base - cH, barW, cH, 4)}" class="s1"/>`
        : `<rect x="${x}" y="${base - cH}" width="${barW}" height="${cH}" class="s1"/>`;
    }
    if (b.other) bars += `<path d="${topRounded(x, base - cH - gap - oH, barW, oH, 4)}" class="s2"/>`;
    const total = totals[i];
    if (total) bars += `<text x="${x + barW / 2}" y="${base - cH - gap - oH - 6}" class="value" text-anchor="middle">${total}</text>`;
    bars += `<text x="${x + barW / 2}" y="${H - B + 18}" class="tick" text-anchor="middle">${b.mv}</text>`;
    // Hit target: the whole column, bigger than the mark.
    bars += `<rect x="${L + band * i}" y="${T}" width="${band}" height="${plotH}" class="hit" data-i="${i}"/>`;
  });

  const pips = Object.entries(stats.pips);
  const pipTotal = pips.reduce((s, [, n]) => s + n, 0);
  const tiles = [
    ["Nonland cards", stats.nonlands],
    ["Lands", stats.lands],
    ["Average mana value", stats.average_mv ?? "n/a"],
  ];
  const table = curve
    .map((b) => `<tr><td>${b.mv}</td><td>${b.creature}</td><td>${b.other}</td><td>${b.creature + b.other}</td></tr>`)
    .join("");

  return `
    <section class="viz-root panel">
      <div class="tiles">${tiles.map(([k, v]) => `<div class="tile-stat"><div class="tile-value">${esc(v)}</div><div class="tile-label">${k}</div></div>`).join("")}</div>
      <div class="chart-head">
        <h3>Mana curve <span class="muted small">(main deck, lands excluded)</span></h3>
        <div class="legend"><span><i class="sw s1"></i>Creatures</span><span><i class="sw s2"></i>Other spells</span></div>
      </div>
      <div class="chart-wrap">
        <svg viewBox="0 0 ${W} ${H}" class="curve" role="img" aria-label="Mana curve bar chart">
          ${grid}${bars}
          <text x="${L + plotW / 2}" y="${H - 2}" class="tick" text-anchor="middle">mana value</text>
        </svg>
        <div class="chart-tip" hidden></div>
      </div>
      <details class="small"><summary>Show as table</summary>
        <table class="data"><thead><tr><th>Mana value</th><th>Creatures</th><th>Other</th><th>Total</th></tr></thead><tbody>${table}</tbody></table>
      </details>
      <h3>Colored mana symbols</h3>
      ${pipTotal
        ? `<div class="pips">${pips.map(([c, n]) => `<span class="pip" title="${PIP_NAMES[c]}"><img src="/icons/${c}.svg" alt="${PIP_NAMES[c]}" /><strong>${n}</strong> <span class="muted">${PIP_NAMES[c]}, ${Math.round((n / pipTotal) * 100)}%</span></span>`).join("")}</div>
           <p class="muted small">Counted from mana costs (hybrid symbols count for both colors). Useful for picking your land split.</p>`
        : `<p class="muted">No colored mana symbols in the main deck.</p>`}
    </section>`;
}

export function bindStats(root, stats) {
  const svg = root.querySelector("svg.curve");
  const tip = root.querySelector(".chart-tip");
  if (!svg) return;
  svg.addEventListener("mousemove", (e) => {
    const hit = e.target.closest(".hit");
    if (!hit) return (tip.hidden = true);
    const b = stats.curve[Number(hit.dataset.i)];
    tip.innerHTML = `<strong>Mana value ${b.mv}</strong><br><i class="sw s1"></i>Creatures ${b.creature}<br><i class="sw s2"></i>Other spells ${b.other}`;
    const box = svg.parentElement.getBoundingClientRect();
    tip.style.left = `${Math.min(e.clientX - box.left + 12, box.width - 150)}px`;
    tip.style.top = `${e.clientY - box.top - 10}px`;
    tip.hidden = false;
  });
  svg.addEventListener("mouseleave", () => (tip.hidden = true));
}
