// Settings that apply to every deck. For now: the default printing of each basic land.
import { api } from "../api.js";
import { refreshActive } from "../state.js";
import { esc, toast } from "../ui.js";
import { openPrintings } from "./printings.js";

export async function renderSettings(root) {
  let data;
  const load = async () => (data = await api("/api/settings/basics"));

  function tile(c) {
    const p = c.printing;
    return `<div class="tile"><button type="button" class="basic-pick" data-oid="${esc(c.oracle_id)}" title="Choose the default ${esc(c.name)}">
        ${c.image_normal ? `<img src="${esc(c.image_normal)}" alt="" loading="lazy" />` : `<span class="noimg">${esc(c.name)}</span>`}
        <strong>${esc(c.name)}</strong>
        <span class="small muted">${p ? `${esc(p.set_name)} (${esc(p.set_code)} ${esc(p.collector_number)})` : "No default chosen"}</span></button></div>`;
  }

  function draw() {
    const main = data.basics.filter((c) => c.common);
    const rest = data.basics.filter((c) => !c.common);
    root.innerHTML = `<h2>Settings</h2>
      <section class="panel"><h3>Basic lands</h3>
        <p class="muted small">Your favourite printing of each basic land, used in all your decks: picture, price and the set code in exports.
          A printing chosen inside a deck goes first for that deck. Click a land to choose.</p>
        ${
          !data.basics.length
            ? `<p>Get the cards on the <a href="#/downloads">Downloads page</a> first.</p>`
            : !data.available
              ? `<p>This needs "Printings and prices" from the <a href="#/downloads">Downloads page</a>.</p>`
              : `<div class="grid small-grid basics">${main.map(tile).join("")}</div>
                 ${rest.length ? `<details ${rest.some((c) => c.printing) ? "open" : ""}><summary>Snow-covered lands and Wastes</summary><div class="grid small-grid basics">${rest.map(tile).join("")}</div></details>` : ""}`
        }
      </section>`;
  }

  const onClick = (e) => {
    const btn = e.target.closest(".basic-pick");
    if (!btn) return;
    const card = data.basics.find((c) => c.oracle_id === btn.dataset.oid);
    openPrintings({
      card,
      chosenId: card.printing?.id,
      note: "The one you pick is used in all your decks.",
      defaultLabel: "No default (standard picture, cheapest price)",
      onPick: async (id) => {
        try {
          data = await api(`/api/settings/basics/${encodeURIComponent(card.oracle_id)}`, { method: "PUT", body: { printing_id: id || null } });
        } catch (err) {
          toast(err.message, "error");
          return false;
        }
        draw();
        toast(id ? `Default ${card.name} chosen` : `No default ${card.name}`);
        refreshActive().catch(() => {});
      },
    });
  };
  root.addEventListener("click", onClick);
  try {
    await load();
    draw();
  } catch (e) {
    root.innerHTML = `<p class="error">${esc(e.message)}</p>`;
  }
  return () => root.removeEventListener("click", onClick);
}
