// Shared app state: the active (under construction) collection, formats, card DB status.
import { api } from "./api.js";

export const state = {
  active: null, // full detail of the active collection, or null
  formats: [], // [{key, name}]
  cardDb: null, // {count, source_updated_at, imported_at}
  pendingReport: null, // import report to show once on the next collection page
};

const listeners = new Set();

export function onActiveChange(fn) {
  listeners.add(fn);
  return () => listeners.delete(fn);
}

export function setActive(detail) {
  state.active = detail;
  listeners.forEach((fn) => fn(detail));
}

export async function refreshActive() {
  setActive(await api("/api/active"));
}

// How many copies of a card the active collection has, per board.
export function activeCounts(oracleId) {
  const out = { main: 0, side: 0, maybe: 0, total: 0 };
  for (const c of state.active?.cards || []) {
    if (c.oracle_id === oracleId) {
      out[c.board] += c.quantity;
      out.total += c.quantity;
    }
  }
  return out;
}

export function formatName(key) {
  return state.formats.find((f) => f.key === key)?.name || key;
}

export function formatOptions(selected) {
  const opts = [`<option value="">No format</option>`];
  for (const f of state.formats) {
    opts.push(`<option value="${f.key}" ${f.key === selected ? "selected" : ""}>${f.name}</option>`);
  }
  return opts.join("");
}
