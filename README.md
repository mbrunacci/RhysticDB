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
uv run uvicorn rhysticdb.main:app --reload      # starts the dev server
```

Then open <http://127.0.0.1:8000> for the demo page, or <http://127.0.0.1:8000/docs>
for the auto-generated API docs.

Download Scryfall's card database (bulk data) into `data/scryfall/`:

```bash
uv run rhysticdb bulk list                    # what's available and whether our copy is current
uv run rhysticdb bulk download oracle_cards   # only downloads if Scryfall has a newer file
uv run rhysticdb bulk status                  # offline: what you have locally and how old it is
uv run rhysticdb bulk clean oracle_cards      # delete one type (asks first; --all for everything, -y to skip the question)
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
│   │   ├── api/routes.py    HTTP endpoints under /api
│   │   ├── cli.py           `rhysticdb` command (bulk data downloads)
│   │   └── scryfall/
│   │       ├── client.py    Polite Scryfall API client (headers, cache, 429 handling)
│   │       ├── ratelimit.py Rate limits, 429 cooldown, cache
│   │       └── bulk.py      Bulk data download / refresh / load
│   └── tests/
├── frontend/                Static demo page (index.html, app.js, style.css)
├── data/                    Local data: bulk dumps, databases (git-ignored)
├── notebooks/               Jupyter notebooks for exploration
└── docs/PLAN.md             Roadmap and architecture notes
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

## Contributing

- Branch off `main`, open a pull request, get one other person to look at it.
- Keep `uv run pytest` and `uv run ruff check .` green.
- Put large data in `data/` (ignored by git), never commit dumps or `.env` files.
