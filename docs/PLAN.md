# RhysticDB plan

A living document. Edit freely as we figure out what we actually want to build.

## Guiding ideas

1. **Local card database first.** Almost every feature needs to query the full card pool
   (oracle text, types, legalities). Doing that through the live API is slow and against
   Scryfall's guidelines, so we load their bulk data into our own database.
2. **Decklists are the real dataset.** Card data alone tells us what cards *do*; decklists
   tell us what people *play together*. Synergy and "EDHREC for 60-card" both need decklists.
3. **Ship small, explorable things.** Notebooks and a simple page are fine. Pick the "real"
   product once we have seen some data.

## Architecture (target)

```
 Scryfall bulk data ─┐
 (daily JSON)        │     ┌──────────────┐      ┌───────────────┐      ┌───────────┐
                     ├───▶ │ ingest jobs  │ ───▶ │  database     │ ───▶ │  FastAPI  │ ───▶ web page
 Decklists / cubes ──┘     │ (Python CLI) │      │ (SQLite or    │      │  /api/... │
 (sources TBD)             └──────────────┘      │  DuckDB)      │      └───────────┘
                                                 └───────────────┘
                                                        ▲
                                                notebooks/ (analysis)
```

Proposed package layout as it grows:

```
backend/src/rhysticdb/
  scryfall/     API client + bulk data downloader
  db/           schema, connection, queries
  ingest/       loaders for cards, decklists, cube lists
  analysis/     synergy scores, co-occurrence, combo detection
  api/          HTTP routes
```

## Phases

### Phase 0: Skeleton (done)
- Repo, README, gitignore, FastAPI app, polite Scryfall client, demo page.

### Phase 1: Local card database
- [x] Rate limiting + 429 cooldown in the Scryfall client.
- [x] Bulk data downloader: `uv run rhysticdb bulk download oracle_cards`.
- Download Scryfall `oracle_cards` bulk file (one entry per unique card) into `data/`.
  Refresh weekly or after set releases (prices are not needed for now).
- [x] Load into SQLite (`uv run rhysticdb cards import`), with a name index that knows both faces
  of double-faced cards. DuckDB can still read the raw `.jsonl.gz` for heavier analysis.
- Key fields: `oracle_id`, `name`, `mana_cost`, `cmc`, `type_line`, `oracle_text`,
  `colors`, `color_identity`, `keywords`, `legalities`, `produced_mana`.
- [x] Deck/cube building uses the local DB (paste lists, legality); browsing search still uses
  Scryfall's search API.

### Phase 1.5: Deck and cube building (done)
- Libraries, create/delete, paste lists (MTGO/Arena/Moxfield), export, viewer/editor.
- Format legality enforced on add/import; validation (copy limits, restricted, sizes).
- "Under construction" + one active collection that search adds to.
- [x] Mana curve and color stats, duplicate a deck.
- [x] Oracle tag breakdown per deck (Scryfall Tagger data, with roll-up into parent tags).
  A good starting point for the synergy work in Phase 3: tags give a vocabulary for
  "what a card does" that we can compare across decks.
- Ideas next: deck notes/description field in the UI, sample hand, import from a
  Moxfield/CubeCobra URL, compare the tag profile of two decks.

### Phase 2: Decklists and cube lists
- Find sources and check their terms of use before scraping anything. Candidates to research:
  - 60-card: tournament results sites (MTGTop8, MTGGoldfish, MTGO league dumps), Moxfield/Archidekt public decks.
  - Cube: CubeCobra (has exports).
- Store decks as `deck(id, format, archetype?, date, source)` + `deck_card(deck_id, oracle_id, qty, board)`.
- Normalize names to `oracle_id` using the local card DB.

### Phase 3: Analysis ideas (pick one or two to start)
- **Synergy / "EDHREC for 60"**: co-occurrence statistics per format. For card A, rank cards B by
  lift = P(B | A) / P(B), filtered to a minimum number of decks. Same idea per archetype.
- **Cube recommender**: given a cube list, suggest cards that often appear alongside its cards
  in other cubes, or that fill archetype gaps (color pairs, curve, removal count).
- **Combo finder**:
  - Short term: reuse an existing combo database (for example Commander Spellbook, worth checking
    its API and license) and filter combos to cards legal in the chosen 60-card format.
  - Longer term / fun: rule-based detection from oracle text (untap loops, ETB + blink, etc.).
- **Fun extras**: oracle text clustering/embeddings to find "cards like this", format staples over time.

### Phase 4: Frontend
- Once we know the product, decide whether to keep plain JS or move to a framework.
- Card pages, deck input box ("paste a decklist, get suggestions"), format selector.

## Open questions
- Which format(s) do we focus on first? (Modern? Pauper? Cube?)
- Where do decklists come from, legally and reliably?
- SQLite vs DuckDB vs Postgres? (Start with DuckDB/SQLite, no server needed.)
- Hosting, if ever: something free (Fly.io, Render, a Raspberry Pi).
