# RhysticDB: notes for Claude

Hobby project by Marco and friends: a web app + analysis toolkit for Magic: The Gathering,
focused on **60-card constructed** (cube features are shelved for now). Long-term goal: help
users build niche decks and make them as competitive as possible (synergy, power, card
suggestions). Read `README.md` (user guide), `docs/DEVELOPMENT.md` (commands, structure, workflow),
`docs/PLAN.md` and `docs/METAGAME.md` for details. The repo is shared with friends now: keep the
README a guide, not notes to self.

## Git workflow
Work on a branch per change (`feature/...`, `fix/...`, `docs/...`) and open a pull request;
don't commit to `main` directly. Commit only when asked.

## Writing style (user preference)
- Never use em dashes in any text or file. Avoid `--` / `---` unless they are syntax.
- Explain things plainly; Marco is comfortable with Python but new to some of this tooling.

## Stack and commands (run from `backend/`, Windows + PowerShell, uv)
- Python 3.10+, FastAPI, httpx, SQLite (`data/rhysticdb.sqlite`, git-ignored), plain HTML/JS
  frontend with ES modules (no build step), served by FastAPI.
- `uv run uvicorn rhysticdb.main:app --reload` then http://127.0.0.1:8000
- `uv run pytest` (178 tests) and `uv run ruff check .` + `uv run ruff format .` must stay green
  (line length 100).
- Card data: `uv run rhysticdb bulk download oracle_cards|oracle_tags`, `uv run rhysticdb cards import`.
- Everything at once (cards, Modern + Pioneer archive, TopDeck if keyed, archetypes):
  `python scripts/download_meta.py` from the repo root.
- Tournament data: `uv run python -m rhysticdb.meta import-archive|import-topdeck|status|suggest|evaluate|archetypes|winrates`.
  `evaluate --embeddings [--unseen 0.1]` tests the theme blends; `suggest --theme 0.5`.
  Re-run `archetypes --format X` after importing new data (deck ids change on re-import).
- Notebook: edit `notebooks/build_metagame.py`, then `uv run python ../notebooks/build_metagame.py`
  writes `notebooks/metagame.ipynb` (committed without outputs: the nbstripout git filter in
  `.gitattributes` strips them; each clone runs `uv run nbstripout --install` once). Run it with
  `uv run jupyter lab ../notebooks/metagame.ipynb`, or execute into the git-ignored
  `notebooks/output/` with `uv run jupyter nbconvert --to notebook --execute
  ../notebooks/metagame.ipynb --output-dir ../notebooks/output`.
  Kernel for other Jupyter installs / VS Code (registered once on Marco's machine):
  `uv run python -m ipykernel install --user --name rhysticdb --display-name RhysticDB`.
- Second notebook, same workflow: `notebooks/build_playstyles.py` writes
  `notebooks/playstyles.ipynb` (how decks get their playstyle). It imports the rules from
  `analysis/playstyle.py`; its `WEIGHTS` and `explain()` mirror `classify` and fail loudly if it
  changes.
- Secrets: `backend/.env` holds `RHYSTICDB_TOPDECK_API_KEY` (git-ignored). Never print or commit it.

## Code map
- `cards/repo.py` local card DB, name matching (`name_key`). `cards/tags.py` Scryfall Tagger
  oracle tags with hierarchy (`tag_closure`), default-hidden non-functional families by tag id
  (`DEFAULT_HIDDEN`, `SELF_ONLY`) and user hide/show prefs (`tag_prefs`).
- `decks/` collections (decks/cubes): parser, formats + validation, stats (mana curve), service.
- `meta/` tournament data: `topdeck.py` client, `decklistcache.py` archive importer,
  `importer.py` shared importer, `schema.py` meta_* tables, `__main__.py` CLI.
- `analysis/` features (deck profiles), cooccurrence (NPMI synergy + suggestions), benchmark
  (similar decks, per-60 gap report), evaluate (hide-cards test), model (per-format cache),
  archetypes (HDBSCAN variants merged into archetypes; `ArchetypeModel.match` places any deck),
  winrates (Swiss only; Bradley-Terry archetype strength, shrunk matchups, month-adjusted card
  effects within an archetype). `FormatModel.gap_actions` turns the 5 biggest gaps into
  Reduce/Increase items with cards (curve rows included), playstyle (rule-based z-scores vs the
  format's archetypes), mana (fitted land-count line, Karsten-style coloured sources),
  embeddings (TF-IDF content vectors for every legal card; deck theme, core cards; suggestions
  blend competitive NPMI fit and theme by log-rank, `theme` 0..1, default 0.5).
- `api/` collections.py, analysis.py (Suggestions tab), routes.py (Scryfall search), pages.py
  (tournament deck, archetype and card pages, `/api/compare?a=&b=` with refs c:<id>, m:<id>,
  a:<format>:<id>). `analysis/compare.py` does the per-60 comparison (lands, MV, curve, tags).
- `frontend/js/views/` library, collection (tabs: Cards, Mana curve, Tags, Suggestions; notes =
  the collection's `description`), search, pages.js (routes `#/meta[/fmt]`, `#/meta/<fmt>/a/<id>`,
  `#/meta/deck/<id>`, `#/card/<oid>[/fmt]`, `#/compare/<a>/<b>`). Tournament decks are read from
  the meta tables, never stored; "Copy to my decks" creates a normal deck. `ui.js` has shared
  helpers (`manaCost`, `colorPips`, `creditHtml` adds the TopDeck.gg line when it is a source).
- `frontend/icons/` mana symbols (W U B R G C), a Land icon and WUBRG.svg, served at `/icons/`.
  All mana symbols go through `ui.js` `manaSymbol()` (Scryfall file names: {W/U} = WU.svg);
  `/api/icons` lists the files at startup. Icons cover 0-20, 100, 1000000, XYZ, WUBRGC, S,
  hybrids, 2/colour, Phyrexian, T, Q (cut from one large symbol sheet). Without a file a
  hybrid is built from its halves, anything else is a CSS text disc. `symbolText()` draws
  symbols in rules text (card popup).
- Deck page extras: `ui.js` `attachAutocomplete` (own dropdown; Tab/Enter take the top name),
  group/sort options (localStorage), custom tags (`collection_cards.tag`, schema v6, PATCH
  `{tag}`), `views/hand.js` sample hand (London mulligan), `views/charts.js` curve split by
  creatures/colour/type plus a card type breakdown, computed in the browser from `d.cards`.
- Printings (optional data, schema v7): `cards/printings.py` imports Scryfall `default_cards`
  (paper only, ~104k rows) into `printings` with usd/eur/tix per finish; `cards import` picks it
  up when downloaded (`download_meta.py --printings`). `collection_cards.printing_id` is the
  chosen printing; `detail()` adds `printings`, per-card `printing`/`prices` (chosen, else the
  cheapest printing) and deck `prices` (main + side). Parser/export keep "(SET) 123".
  Default basic lands for all decks: `app_state` key `default_basics` ({oracle_id: printing id}),
  Settings tab (`api/settings.py`, `views/settings.js`); a deck's own choice wins and
  `printing.is_default` marks the default. `views/printings.js` is the shared picker.
- `downloads/`: Downloads tab (`#/downloads`, `api/downloads.py`). `jobs.py` runs our own CLI
  commands as subprocesses, one job at a time (cancel stops the process tree; jobs are in memory),
  `catalog.py` has the status per Scryfall file and per format (archive / recent / archetypes)
  and builds the job steps. When a job ends, `main.py` clears the model `CACHE`. The CLI's
  progress lines ("n/m files", "n/m requests", "downloaded x of y") drive the progress bars.
- `main.py` sends `Cache-Control: no-cache` for page files so a pull never mixes old cached JS.

## Rules we follow
- Scryfall: own User-Agent + Accept headers, rate limits (2/s search-type endpoints, 10/s
  others), respect 429, use bulk data for anything heavy, cache 24 h, don't crop card images.
- Tags: track by stable `id`, never by label (Scryfall tag docs); users can hide any tag.
- TopDeck.gg: 5 searches/minute; show "Data provided by TopDeck.gg" with a link wherever shown.
- MTGODecklistCache archive (github.com/Badaro/MTGODecklistCache): no licence file, so local
  analysis only, never republish. It stopped in June 2025 (historical data).
- SQLite files on this machine can't be written from a sandboxed/mounted shell; run DB commands
  natively on Windows. Tests use a temp DB (see `tests/conftest.py`).

## Data state (2026-12-09)
- Cards 35,420, tags 4,609. Archive imported for modern (53,280 lists, 2024-07 to 2025-06) and
  pioneer (24,687 lists). ~68k Swiss matches with both decklists (mostly melee.gg events;
  MTGO archive rounds are playoffs only, flagged `is_playoff`). 2,496 draws.
- TopDeck (solved 2026-12-09): the API and our parser work. Most players simply don't share
  lists: modern last 90 days = 66 events (max 31 players), 54 of 598 entries with lists (~9%),
  all of them in Sep/Oct 2026; pioneer ~2 events per 90 days. Where lists exist, TopDeck sends
  both `decklist` text and `deckObj` (+ a non-card `metadata` section we skip). TopDeck is mainly
  cEDH (EDH: ~1/3 of players share lists). No archetype labels anywhere.

- Archetypes built 2026-12-09: modern 39 (7.8% of lists fit none), pioneer 46 (5.1%). Names are
  "{colours} {most typical spell} {playstyle}"; colourless decks (Tron) get their few coloured
  spells' colour. `archetypes --relabel` renames without re-clustering. Cards have
  `produced_mana` since schema v4 and `image_back` (two-sided cards, 493 of them) since v5;
  re-run `cards import` on an older database. `ui.js` `cardImage()` draws every card image and
  adds the flip button when `image_back` is set.
  Tables: meta_archetype_models, meta_archetypes, meta_deck_archetypes.

## Current task
None in progress. Steps 1 to 4 are done (embeddings 2026-12-09: theme blend slider in the
Suggestions tab, theme rows kept out of Reduce; item2vec lost to NPMI and was dropped).
Hide-cards recall@10 on pioneer: NPMI 88%, 25% theme 83%, 50% theme 59%, popularity 35%.

## Agreed plan after that (in order)
1. Done: notebook (`notebooks/`) visualising the metagame analysis: metagame over time, card
   popularity, synergy network, hide-cards results (84% recall@10 vs 21% popularity on modern),
   suggestions for an example deck. Add jupyter/plotting deps to the dev group.
2. Done: archetypes: cluster decks automatically (no labels exist), usable in the app too.
3. Done: win rates: archetype win rates + matchup table (Bradley-Terry), card win rates within an
   archetype with Bayesian shrinkage, Swiss rounds only, draws = half a win, confidence intervals.
   Remember the archive is 6 to 18 months old (bans since).
4. Done: embeddings (content vectors from text, types, tags) and theme-aware suggestions for
   niche decks; judged with the hide-cards test (also with never-played cards hidden).
Done 2026-12-10: TopDeck credit everywhere, deck notes, Meta/archetype/tournament deck/card pages,
deck comparison. Shelved: cube features. Later ideas: combo finder, consistency rating.
