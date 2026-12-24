// Sample hand: shuffle the main deck, draw seven, mulligan (London rule) and draw on.
import { cardImage, esc, openCardModal } from "../ui.js";

const isLand = (c) => (c.type_line || "").split(" // ")[0].includes("Land");

function shuffled(list) {
  const a = [...list];
  for (let i = a.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [a[i], a[j]] = [a[j], a[i]];
  }
  return a;
}

export function renderHand(root, d) {
  // One entry per copy, so four copies are four times as likely to be drawn.
  const deck = d.cards.filter((c) => c.board === "main").flatMap((c) => Array(c.quantity).fill(c));
  let library = [];
  let hand = [];
  let mulligans = 0; // London mulligan: draw seven, then put this many on the bottom
  let toBottom = 0;
  let drawn = 0; // cards drawn after the opening hand (one per turn)

  function deal(isMulligan) {
    mulligans = isMulligan ? mulligans + 1 : 0;
    toBottom = mulligans;
    drawn = 0;
    library = shuffled(deck);
    hand = library.splice(0, 7);
    draw();
  }

  function cardHtml(c, i) {
    const label = toBottom ? "Put on the bottom" : "Card details";
    return `<div class="hand-card ${i >= hand.length - drawn ? "new" : ""}" data-i="${i}" title="${label}" data-preview="${esc(c.image_normal || "")}">${cardImage(c)}</div>`;
  }

  function draw() {
    if (!deck.length) {
      root.innerHTML = `<p class="muted">Add cards to the main deck to draw a sample hand.</p>`;
      return;
    }
    const lands = hand.filter(isLand).length;
    const status = toBottom
      ? `<strong>Mulligan to ${7 - mulligans}:</strong> click ${toBottom} card${toBottom === 1 ? "" : "s"} to put on the bottom.`
      : `${hand.length} cards in hand: <strong>${lands}</strong> land${lands === 1 ? "" : "s"}, ${hand.length - lands} spell${hand.length - lands === 1 ? "" : "s"}${drawn ? ` (${drawn} drawn after the opening hand)` : ""}. ${library.length} left in the library.`;
    root.innerHTML = `
      <section class="panel">
        <div class="row">
          <button data-hand="new">New hand</button>
          <button data-hand="mull" class="secondary" ${mulligans >= 6 ? "disabled" : ""}>Mulligan</button>
          <button data-hand="draw" class="secondary" ${toBottom || !library.length ? "disabled" : ""}>Draw a card</button>
          <span class="muted small">${deck.length}-card main deck, shuffled fresh for every hand.</span>
        </div>
        <p class="hand-status">${status}</p>
        <div class="hand">${hand.map(cardHtml).join("")}</div>
      </section>`;
  }

  root.addEventListener("click", (e) => {
    const act = e.target.closest("[data-hand]")?.dataset.hand;
    if (act === "new") return deal(false);
    if (act === "mull") return deal(true);
    if (act === "draw" && library.length && !toBottom) {
      hand.push(library.shift());
      drawn++;
      return draw();
    }
    const el = e.target.closest(".hand-card");
    if (!el || e.target.closest(".flip")) return;
    const i = Number(el.dataset.i);
    if (toBottom) {
      library.push(...hand.splice(i, 1));
      toBottom--;
      draw();
    } else {
      openCardModal(hand[i]);
    }
  });

  deal(false);
}
