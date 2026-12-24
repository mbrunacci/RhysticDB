# RhysticDB

A web app and analysis toolkit for **60-card constructed Magic: The Gathering** (Modern,
Pioneer and other formats). It helps you build decks, especially niche ones, and make them as
competitive as possible, by comparing them with tens of thousands of real tournament decklists.

It is a hobby project by a group of friends. It runs on your own computer: there is no hosted
version.

## What it can do

**Build decks**
- Search cards with [Scryfall syntax](https://scryfall.com/docs/syntax) and add them to the deck
  you are building, limited to cards legal in its format, or add them by name (Tab or Enter
  completes the name).
- Paste lists from MTGO, MTG Arena, Moxfield or plain `4 Lightning Bolt` lines, and export them
  again. Unknown names get "did you mean" suggestions.
- Format rules are checked as you go: legality, copy limits, restricted cards, deck and
  sideboard size.
- Group the card list by card type, mana value, colour or your own custom tags, and sort it by
  name or mana value.
- Each deck has a mana curve (split by creatures, colour or card type) with a full card type
  breakdown, a sample hand to draw and mulligan, a breakdown of what its cards do (based on
  [Scryfall Tagger](https://tagger.scryfall.com) tags, which you can hide or show), and notes.
- Optional: choose which printing of each card a deck uses, and see what cards and the whole
  deck cost (US dollars, euros or MTGO tix). Pasted lists and exports keep set codes like
  `4 Lightning Bolt (2X2) 117`. The Settings tab holds your favourite basic lands, used in every
  deck. See "Optional: printings and prices" below.

**Learn from the metagame**
- **Meta pages** for each format: its archetypes (found automatically by grouping decklists),
  their share, playstyle (Aggro, Midrange, Control, Ramp, Combo), win rate and matchups.
- **Archetype, card and tournament deck pages**: typical cards, what a card is played with,
  recent lists. Any tournament deck can be copied into your own decks.
- **Compare** two decks, or your deck with an archetype's average list.

**Improve your deck** (Suggestions tab)
- The closest archetype, its win rate and your deck's playstyle.
- The biggest differences from similar tournament lists ("too few 2-drops"), with cards to cut
  or add, and a mana base check (land count, coloured sources).
- Card suggestions, balanced with a slider between what competitive decks play and what fits
  your deck's own theme, so niche decks keep their identity.

**Manage your data** (Downloads tab)
- See which card data and tournament decklists you have, how old they are and how much disk
  space they use, and download or update them with a button: cards, card tags, printings and
  prices, and per format the archive and recent tournaments.

## Getting started

You need [Git](https://git-scm.com/downloads), Python 3.10 or newer and
[uv](https://docs.astral.sh/uv/getting-started/installation/) (the tool that installs the
Python packages).

```bash
git clone https://github.com/mbrunacci/RhysticDB.git
cd RhysticDB
python scripts/download_meta.py
```

The script downloads the card database from Scryfall and the Modern and Pioneer tournament
decklists, then finds the archetypes. The first run takes about 10 to 15 minutes and needs
roughly 1 GB of disk space.

Then start the app:

```bash
cd backend
uv run uvicorn rhysticdb.main:app
```

and open <http://127.0.0.1:8000>.

From then on, the **Downloads** tab in the app keeps your data fresh (say, after a set release)
and fetches more formats: Standard, Legacy, Vintage and Pauper besides Modern and Pioneer. You
can also skip the script: run `uv sync` in `backend/`, start the app and download what you want
there, starting with the cards.

**Optional: recent tournaments.** The archive the script uses stops in June 2025. For newer
events, get a free [TopDeck.gg API key](https://topdeck.gg/developers), copy `.env.example` to
`backend/.env`, put the key in it and use the Downloads tab. Few players share their lists
there, so expect a handful of decks rather than thousands.

**Optional: printings and prices.** Download "Printings and prices" in the Downloads tab, or
run the script with `--printings` (about 80 MB more download and 60 MB more database), to get
every English printing of every card with Scryfall's daily prices. Without it the app shows one
picture per card and no prices. Scryfall updates prices daily; press Update to refresh them.

## Where the data comes from

- **Cards**: [Scryfall](https://scryfall.com) bulk data and card tags. Prices also come from
  Scryfall (TCGplayer for dollars, Cardmarket for euros, Cardhoarder for tix) and are only as
  fresh as your last download.
- **Tournament decklists and results**:
  [MTGODecklistCache](https://github.com/Badaro/MTGODecklistCache), an archive of MTGO,
  melee.gg and TopDeck results from July 2024 to June 2025. It has no licence, so we only use it
  locally and never republish it: please don't share numbers or screenshots from it publicly.
- **Recent events**: Data provided by [TopDeck.gg](https://topdeck.gg).

Keep in mind that the archive is historical: bans and new sets since mid 2025 aren't reflected.

## Status and roadmap

Working today: deck building, the card database, tournament imports for Modern and Pioneer,
archetypes, playstyles, win rates, card suggestions and the meta pages.

In development or planned:
- **Combo detection** using [Commander Spellbook](https://commanderspellbook.com) data, which
  would also fix playstyles for combo decks the rules miss today.
- **Consistency rating** for a deck (how often it does its thing).
- More data sources (MTGTop8) and import from a Moxfield URL.
- **Cube** support exists in a basic form (cube lists, singleton checks) but is on hold.

More detail in [docs/PLAN.md](docs/PLAN.md).

## Documentation

- [docs/DEVELOPMENT.md](docs/DEVELOPMENT.md): working on the code: branches, tests, all
  commands, project structure, data rules.
- [docs/METAGAME.md](docs/METAGAME.md): how the analysis works (synergy, archetypes,
  playstyles, win rates, suggestions) and how well it does.
- `notebooks/`: Jupyter notebooks that show the analysis step by step (`metagame.ipynb`,
  `playstyles.ipynb`).

## Legal

RhysticDB is unofficial Fan Content permitted under the
[Wizards of the Coast Fan Content Policy](https://company.wizards.com/fancontentpolicy). Not
approved or endorsed by Wizards. Portions of the materials used are property of Wizards of the
Coast. Card data and images come from [Scryfall](https://scryfall.com); RhysticDB is not
affiliated with or endorsed by Scryfall.
