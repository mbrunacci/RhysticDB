# Developer guide

Everything you need to work on RhysticDB. For what the app does and how to install it, see the
[README](../README.md). All commands run from `backend/` unless noted.

## Workflow

- `main` is always working code. Start every change on its own branch:
  `git switch -c feature/short-name` (or `fix/...`, `docs/...`).
- Commit on the branch, push it (`git push -u origin feature/short-name`) and open a pull request
  on GitHub. Ask one other person to look at it before merging.
- Before pushing, keep these green:

  ```bash
  uv run pytest            # tests (they use a temporary database, never yours)
  uv run ruff check .      # lint
  uv run ruff format .     # formatting (line length 100)
  ```

- Never commit `data/` contents, `.env` files or notebook outputs (all git-ignored or stripped).

## Card data (Scryfall)

```bash
uv run rhysticdb bulk list                    # available bulk files and whether ours is current
uv run rhysticdb bulk download oracle_cards   # downloads only if Scryfall has a newer file
uv run rhysticdb bulk download oracle_tags    # card tags (Scryfall Tagger)
uv run rhysticdb bulk download default_cards  # optional: every printing with prices (~80 MB)
uv run rhysticdb bulk status                  # offline: what you have and how old it is
uv run rhysticdb bulk clean oracle_cards      # delete a download (--all, -y to skip the question)
uv run rhysticdb cards import                 # (re)build the card tables in data/rhysticdb.sqlite
                                              # (also tags and printings, when downloaded)
uv run rhysticdb cards import --only printings  # just cards, tags or printings
uv run rhysticdb cards status
```

Bulk files are kept compressed as JSON Lines in `data/scryfall/`. In Python,
`BulkDataManager(client).load("oracle_cards")` gives a list of card dicts (`iter_records(...)`
streams them).

## Tournament data

`scripts/download_meta.py` (from the repository root) runs the whole pipeline. The single steps:

```bash
uv run python -m rhysticdb.meta import-archive --format modern   # MTGODecklistCache, no key
uv run python -m rhysticdb.meta import-topdeck --format modern   # TopDeck.gg, needs a key
uv run python -m rhysticdb.meta archetypes --format modern       # rerun after every import
uv run python -m rhysticdb.meta status
uv run python -m rhysticdb.meta suggest --collection 3           # 3 = deck id from the URL
uv run python -m rhysticdb.meta evaluate --format modern         # hide-cards test
uv run python -m rhysticdb.meta winrates --format modern
```

How the analysis works (synergy, archetypes, playstyles, win rates, theme suggestions) is
described in [METAGAME.md](METAGAME.md).

## The Downloads page

`downloads/catalog.py` knows what can be downloaded, what the database has, and which commands
fetch it. `downloads/jobs.py` runs those commands (the same ones as above) in a separate process,
one job at a time, and keeps their output for the page. So a new kind of download is a command
line command first, and then an entry in `catalog.py`. Print `400/1600 files`, `3/12 requests` or
`downloaded 5 MB of 80 MB` in a command to get a progress bar.

Jobs live in memory: restarting the server (also when `--reload` sees a changed file) stops them.
That is safe, just start the download again.

## Mana symbols

Every mana symbol in the app (mana costs, colour pips and symbols in rules text) is drawn by
`manaSymbol()` in `frontend/js/ui.js`, from `frontend/icons/<name>.svg`. File names follow
Scryfall's: the symbol without braces or slashes, so `{2}` is `2.svg`, `{X}` is `X.svg`,
`{W/U}` is `WU.svg`, `{2/W}` is `2W.svg`, `{G/P}` is `GP.svg` and `{G/U/P}` would be `GUP.svg`
(`{∞}` and `{½}` are `INFINITY.svg` and `HALF.svg`). The app asks `/api/icons` which files exist
when it starts, so dropping in a new SVG and reloading the page is all it takes.

The icons cover 0 to 20, 100, 1000000, X Y Z, the five colours, colourless, snow, all ten
hybrids, 2/colour, Phyrexian, tap and untap. Most were cut out of one large sheet of symbols.
A symbol with no file is still drawn: a hybrid (like `{C/W}` or `{G/U/P}`) is put together from
its two halves, and anything else (like `{E}` or `{21}`) becomes a grey disc with its text, in
the same colours and font as the icons.

## Notebooks

The notebooks are generated from Python scripts, so their code is easy to review:

```bash
uv run nbstripout --install                         # once per clone: strips outputs on commit
uv run python ../notebooks/build_metagame.py        # writes notebooks/metagame.ipynb
uv run python ../notebooks/build_playstyles.py      # writes notebooks/playstyles.ipynb
uv run jupyter lab ../notebooks/metagame.ipynb      # open and run one
```

To run one without opening it, execute it into the git-ignored `notebooks/output/`:
`uv run jupyter nbconvert --to notebook --execute ../notebooks/metagame.ipynb --output-dir ../notebooks/output`.
Executed notebooks contain archive numbers, which must not be published (see below).

## Project structure

```
RhysticDB/
├── backend/                  Python package and tests (run commands from here)
│   ├── src/rhysticdb/
│   │   ├── main.py           FastAPI app, also serves frontend/
│   │   ├── config.py         Settings (environment variables prefixed RHYSTICDB_)
│   │   ├── cli.py            `rhysticdb` command: bulk data, card import
│   │   ├── db.py             SQLite schema and connection
│   │   ├── scryfall/         Polite API client (headers, rate limits, cache), bulk downloads
│   │   ├── cards/            Local card database (repo.py), card tags (tags.py), printings and prices (printings.py)
│   │   ├── decks/            Deck list parser, format rules, mana curve, deck service
│   │   ├── downloads/        The Downloads page: what we have, background jobs
│   │   ├── meta/             Tournament data: archive and TopDeck importers, CLI
│   │   ├── analysis/         Synergy, archetypes, playstyles, win rates, suggestions, mana
│   │   └── api/              HTTP routes used by the frontend
│   └── tests/
├── frontend/                 Static web app, no build step (index.html, style.css, js/)
├── notebooks/                Notebook build scripts and the generated notebooks
├── scripts/download_meta.py  One-shot download of cards and tournament data
├── data/                     Card and tournament data, database (git-ignored)
└── docs/                     Roadmap (PLAN.md), analysis (METAGAME.md), this guide
```

## Using Scryfall data responsibly

We depend on Scryfall's generosity, so we follow their rules
([API docs](https://scryfall.com/docs/api), [rate limits](https://scryfall.com/docs/api/rate-limits)):

- Every request sends our own `User-Agent` (`RhysticDB/<version>`) and an `Accept` header. Use
  the client in `scryfall/client.py` rather than calling the API directly.
- Rate limits: 2 requests a second for search-type endpoints, 10 for the rest. After a `429` the
  client stops for 30 s (doubling on repeats, up to 10 minutes).
- Cache responses for at least 24 hours, and use the bulk files for anything heavy.
- Don't just republish Scryfall data; don't crop, recolour or watermark card images; don't use
  their logo or paywall the data.
- Card tags are tracked by their stable id, never by label, as
  [Scryfall's tag docs](https://scryfall.com/docs/api/tags) ask.

## Tournament data rules

- **TopDeck.gg**: at most 5 searches a minute, and every page that shows its data needs a
  visible "Data provided by TopDeck.gg" credit with a link.
- **MTGODecklistCache**: the archive has no licence file, so we use it for local analysis only
  and never republish its data (this includes executed notebooks and screenshots of numbers).
