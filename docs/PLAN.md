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
- [x] Deck notes, compare two decks (or a deck and an archetype) per 60 cards.
- Ideas next: sample hand, import from a Moxfield/CubeCobra URL.

### Phase 2: Decklists and cube lists
- [x] Tournament decklists with match results: TopDeck.gg API (needs key) and the
  MTGODecklistCache archive (no key, up to mid 2025). See docs/METAGAME.md.
- [x] Stored as meta_events / meta_decks / meta_deck_cards / meta_matches, names matched to oracle ids.
- Still open: cube lists (CubeCobra exports), MTGTop8 as an extra placements-only source.
- Find sources and check their terms of use before scraping anything. Candidates to research:
  - 60-card: tournament results sites (MTGTop8, MTGGoldfish, MTGO league dumps), Moxfield/Archidekt public decks.
  - Cube: CubeCobra (has exports).
- Store decks as `deck(id, format, archetype?, date, source)` + `deck_card(deck_id, oracle_id, qty, board)`.
- Normalize names to `oracle_id` using the local card DB.

### Phase 3: Analysis ideas (pick one or two to start)
Done (whiteboard steps 1 to 3):
- [x] Co-occurrence synergy (NPMI) and card suggestions, deck synergy score.
- [x] Comparison with the most similar tournament lists (profile = curve, lands, tag counts).
- [x] Hide-cards test vs. a popularity baseline. Modern, 53k decks: 84% recall@10 vs 21%.
- [x] Suggestions tab in the web app, model cached per format.
- [x] Metagame notebook (`notebooks/metagame.ipynb`).
- [x] Playstyle notebook (`notebooks/playstyles.ipynb`).
- [x] Archetypes by clustering decklists (no source labels them); closest archetypes and their
  missing typical cards in the Suggestions tab. See docs/METAGAME.md.

Next (whiteboard step 4 onwards):
- Done: card embeddings from rules text, types and tags; deck theme and core cards protected
  from cuts; suggestions blend competitive fit and theme with a slider (item2vec tested and
  dropped: it lost to NPMI). See docs/METAGAME.md.
- Done: win rates (archetypes, matchups, cards within an archetype), see docs/METAGAME.md.
- Done: curve gaps, land count and colour source suggestions; playstyles in archetype names.
- Combo detection from combo data (Commander Spellbook) to fix the playstyles it misses.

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
- [x] Card, archetype and tournament deck pages (2026-12-10).
- Deck input box ("paste a decklist, get suggestions"), format selector.

## Decided
- Focus: 60-card constructed, Modern and Pioneer first. Cube is on hold.
- Storage: SQLite (`data/rhysticdb.sqlite`), no server needed.
- Decklists: the MTGODecklistCache archive (local analysis only) and TopDeck.gg.

## Open questions
- Where do *current* decklists come from, legally and reliably? (The archive stops in June 2025.)
- Hosting, if ever: something free (Fly.io, Render, a Raspberry Pi). Hosting would rule out the
  archive, which can't be republished.
