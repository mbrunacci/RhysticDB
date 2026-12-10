# RhysticDB

A hobby collaboration between friends to explore and analyze Magic: The Gathering cards,
with a focus on **60-card constructed** and **cube** (as opposed to Commander, which
is already well covered by EDHREC).

The goal is still open. Ideas we are playing with:

- **Synergy recommender**: "you play X, people who play X also play Y" for 60-card decks and cubes.
- **EDHREC for 60-card formats**: per-card and per-archetype pages built from real decklists.
- **Combo finder**: surface infinite or near-infinite combos that are legal in a given 60-card format.

See [docs/PLAN.md](docs/PLAN.md) for the rough roadmap and architecture.

## Tech stack (for now)

| Part      | Choice                                                    | Why                                             |
| --------- | --------------------------------------------------------- | ----------------------------------------------- |
| Backend   | Python 3.10+, FastAPI, httpx                              | Easy to learn, great for data analysis          |
| Packaging | [uv](https://docs.astral.sh/uv/)                          | Fast, one tool for venv + deps                  |
| Frontend  | Plain HTML/CSS/JS                                         | No build step while we figure out what we build |
| Card data | [Scryfall API](https://scryfall.com/docs/api) + bulk data | Free, complete, well documented                 |

Everything here is easy to swap later (for example a React/Svelte frontend, or SQLite/DuckDB/Postgres for storage).

## Getting started

Prerequisites: Python 3.10+ and [uv](https://docs.astral.sh/uv/getting-started/installation/).

```bash
git clone https://github.com/mbrunacci/RhysticDB.git
cd RhysticDB/backend
uv sync                                         # creates .venv and installs deps
uv run nbstripout --install                     # once per clone: strips notebook outputs on commit
uv run uvicorn rhysticdb.main:app --reload      # starts the dev server
```

Then open <http://127.0.0.1:8000> for the app, or <http://127.0.0.1:8000/docs>
for the auto-generated API docs.

**First time only:** decks and cubes need the local card database. In `backend/`:

```bash
uv run rhysticdb bulk download oracle_cards   # ~25 MB from Scryfall
uv run rhysticdb bulk download oracle_tags    # ~6 MB, optional: enables the deck tag breakdown
uv run rhysticdb cards import                 # loads both into data/rhysticdb.sqlite
```

Re-run both now and then (weekly, or after a set release) to pick up new cards.

## What the app does so far

- **Search** cards with [Scryfall syntax](https://scryfall.com/docs/syntax). When a deck is being built,
  results can be limited to cards legal in its format, and each result has **+ Main / + Side** buttons.
- **Deck and cube libraries**: create (optionally from a pasted list), open, delete.
- **Formats**: give a deck or cube a format (Modern, Pauper, Legacy, ...) and illegal cards are refused
  when adding or importing. Changing the format later keeps the cards but flags the illegal ones.
- **Validation**: copy limits across main + sideboard (basic lands, Relentless Rats and Seven Dwarves
  handled), restricted cards, 60-card minimum, 15-card sideboard; singleton warnings for cubes.
- **Paste lists** from MTGO, MTG Arena, Moxfield or plain `4 Lightning Bolt` lines. Unknown names get
  "did you mean" suggestions. **Export** gives a plain list back.
- **Viewer/editor**: list view (grouped by card type for decks, by color for cubes) or image view;
  change quantities, move between main/side/maybe, remove, add by name.
- **Under construction**: any number of decks/cubes can be marked under construction; one is the
  _active_ one (Building menu in the header) that search adds to. They stay marked until you
  remove them with the × in the Building menu or on the deck's page.
- **Duplicate** a deck or cube (from its page or the library) to try out variations.
- **Mana curve** tab: curve split into creatures and other spells, land count, average mana value,
  and colored mana symbols per color.
- **Tags** tab: what the deck does, based on [Scryfall Tagger](https://tagger.scryfall.com) oracle tags
  (for example "spot removal", "cantrip", "draw engine"). Counts can roll up into parent tags
  ("spot removal" also counts as "removal"), and "key card" marks strong taggings.
  Scryfall has no field for "this tag is about gameplay", so tag families about names, print cycles,
  errata and trivia are hidden by default (list in `backend/src/rhysticdb/cards/tags.py`, by tag id).
  Hide or show any tag yourself from the Tags tab; choices are stored by tag id and survive the daily
  tag updates, as [Scryfall's tag docs](https://scryfall.com/docs/api/tags) recommend.
  The card details popup also lists each card's tags.
- **Suggestions** tab: compares the deck with tens of thousands of real tournament decklists.
  Shows a deck analysis (synergy score, the closest archetype, found automatically by clustering
  the decklists, with its tournament win rate and matchups), then the five biggest differences
  from the most similar tournament lists ("Reduce power boost", "Increase 2-drops") with the
  cards to cut or add for each, a mana base check (recommended land count, enough sources of each
  colour, lands to add or cut), then more cards that fit. Archetypes and your deck get a
  playstyle (Aggro, Midrange, Control, Ramp, Combo). It also works out your deck's theme (for
  example "Cat, creature tokens") and keeps it safe from "cut this" advice, and a slider balances
  suggestions between what competitive decks play and what fits your theme, including cards no
  tournament deck plays.
  Needs imported tournament data, see below and
  [docs/METAGAME.md](docs/METAGAME.md).
- **Notes** on every deck and cube (saved as you type).
- **Double-faced cards** get a flip button on their image to show the other face.
- **Meta** pages: each format's archetypes with share, playstyle and win rate; an archetype page
  with its typical cards, every matchup and recent decklists; a page per tournament deck (read
  straight from the tournament data) that you can copy into your own decks; a card page with how
  tournament decks use the card, what it is played with and cards like it. Cards and archetypes
  link to their pages throughout the app.
- **Compare** two decks (or your deck and an archetype's average) per 60 cards: lands, mana value,
  curve and what the cards do (tags), biggest differences first.

Download Scryfall's card database (bulk data) into `data/scryfall/`:

```bash
uv run rhysticdb bulk list                    # what's available and whether our copy is current
uv run rhysticdb bulk download oracle_cards   # only downloads if Scryfall has a newer file
uv run rhysticdb bulk status                  # offline: what you have locally and how old it is
uv run rhysticdb bulk clean oracle_cards      # delete one type (asks first; --all for everything, -y to skip the question)
uv run rhysticdb cards import                 # (re)build the local card database (+ oracle_tags if downloaded)
uv run rhysticdb cards status
```

Import tournament decklists for the Suggestions tab (details in [docs/METAGAME.md](docs/METAGAME.md)):

```bash
uv run python -m rhysticdb.meta import-archive --format modern   # public archive, no key needed
uv run python -m rhysticdb.meta import-topdeck --format modern   # current events, needs a TopDeck key
uv run python -m rhysticdb.meta status
uv run python -m rhysticdb.meta evaluate --format modern         # how good are the suggestions?
```

`oracle_cards` (one entry per unique card, about 25 MB compressed) is what we need for gameplay analysis.
Scryfall now serves bulk files as gzip-compressed JSON Lines; we keep them compressed in
`data/scryfall/oracle_cards.jsonl.gz`. In Python, `BulkDataManager(client).load("oracle_cards")`
gives you a list of card dicts (or `iter_records(...)` to stream them). DuckDB can query the file
directly: `SELECT name, type_line FROM read_json('data/scryfall/oracle_cards.jsonl.gz')`.

`oracle_tags` (community gameplay tags like "card draw" or "sacrifice outlet") is also worth a look for synergy work.

Run tests and lint:

```bash
cd backend
uv run pytest
uv run ruff check .
```

## Project structure

```
RhysticDB/
├── backend/                 Python package (FastAPI app, Scryfall client, analysis code)
│   ├── src/rhysticdb/
│   │   ├── main.py          App entrypoint, also serves frontend/
│   │   ├── config.py        Settings (env vars prefixed RHYSTICDB_)
│   │   ├── cli.py           `rhysticdb` command (bulk data, card import)
│   │   ├── db.py            SQLite schema and connection
│   │   ├── cards/           Local card database (repo.py) and oracle tags (tags.py)
│   │   ├── decks/           Decks and cubes: list parser, format rules, stats, service
│   │   ├── api/             HTTP routes (collections.py: decks/cubes, analysis.py: suggestions,
│   │   │                    routes.py: Scryfall search)
│   │   ├── meta/            Tournament data: TopDeck client, archive importer, `python -m rhysticdb.meta`
│   │   ├── analysis/        Deck profiles, co-occurrence synergy, similar decks, hide-cards test
│   │   └── scryfall/
│   │       ├── client.py    Polite Scryfall API client (headers, cache, 429 handling)
│   │       ├── ratelimit.py Rate limits, 429 cooldown, cache
│   │       └── bulk.py      Bulk data download / refresh / load
│   └── tests/
├── frontend/                Static app, no build step (index.html, style.css, js/ modules)
├── data/                    Local data: bulk dumps, rhysticdb.sqlite (git-ignored)
├── notebooks/               Jupyter notebooks for exploration
├── docs/PLAN.md             Roadmap and architecture notes
└── docs/METAGAME.md         Tournament data and the suggestion engine
```

## Using Scryfall data responsibly

We depend on Scryfall's generosity, so please follow their rules
([API docs](https://scryfall.com/docs/api), [rate limits](https://scryfall.com/docs/api/rate-limits)):

- Every request must send our own `User-Agent` (`RhysticDB/<version>`) and an `Accept` header.
  The client in `backend/src/rhysticdb/scryfall/client.py` does this for you; use it rather than calling the API directly.
- Rate limits: 2 req/s for `/cards/search`, `/cards/named`, `/cards/random`, `/cards/collection`;
  10 req/s for everything else. Never ignore a `429`. Our client enforces all of this: after a 429 it
  stops contacting Scryfall for 30s (doubling on repeated 429s, up to 10 min). The web server fails
  fast with a 503 during the cooldown; scripts (`wait_on_rate_limit=True`) sleep through it and retry once.
- Cache responses for at least 24 hours. For anything bulk (whole card pool, many lookups,
  analysis), download the daily **bulk data** files instead of calling the API in a loop.
- Do not just republish or proxy Scryfall data; our project has to add its own value.
- Do not crop, distort, recolor or watermark card images, and keep the artist and copyright visible.
- Do not use Scryfall's logo or imply they endorse us. Do not paywall the data.

RhysticDB is unofficial Fan Content permitted under the
[Wizards of the Coast Fan Content Policy](https://company.wizards.com/fancontentpolicy).
Not approved or endorsed by Wizards. Portions of the materials used are property of Wizards of the Coast.

## Tournament data sources

- [TopDeck.gg](https://topdeck.gg) API: free key, 5 searches a minute. Its terms require a visible
  "Data provided by TopDeck.gg" credit with a link wherever the data is shown (every page with tournament data adds it when TopDeck is a source).
- [MTGODecklistCache](https://github.com/Badaro/MTGODecklistCache): public archive of MTGO, melee.gg and
  topdeck.gg results up to mid 2025. It has no licence file, so we only use it locally for analysis
  and never republish it.

## Contributing

- Branch off `main`, open a pull request, get one other person to look at it.
- Keep `uv run pytest` and `uv run ruff check .` green.
- Put large data in `data/` (ignored by git), never commit dumps or `.env` files.
