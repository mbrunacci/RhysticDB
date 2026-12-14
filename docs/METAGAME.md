# Metagame data and card suggestions

Steps 1 to 3 of the recommender plan (see the whiteboard): import competitive decklists
with match results, suggest cards, compare decks with similar successful decks, and measure
how good the suggestions are. Results show up in the **Suggestions** tab of every deck.

## Two data sources

| | MTGODecklistCache archive | TopDeck.gg API |
|---|---|---|
| Key needed | no | yes (free) |
| Covers | MTGO top 32 and 5-0 lists, melee.gg and topdeck.gg events | paper events on TopDeck |
| Dates | archive stopped mid 2025 | current |
| Match results | full rounds for melee/topdeck, playoffs only for MTGO | full rounds |
| Use | local analysis only (no licence file: don't republish) | show "Data provided by TopDeck.gg" |

Start with the archive (no key), add TopDeck for current data:

```bash
uv run python -m rhysticdb.meta import-archive --format modern     # ~1 min download, ~30 s import
```

The archive is downloaded to `data/MTGODecklistCache` (git-ignored, about 330 MB on disk for
the default sources; `--old-mtgo` adds MTGO 2020 to June 2024, another ~1 GB). Each format is
added to the same download. Once imported you can delete that folder; the decks stay in the
database. `--since 2024-07-01` is the default date filter.

## TopDeck setup (once)

1. Get a free API key at <https://topdeck.gg/developers>.
2. Put it in `backend/.env` (git-ignored, never commit it):

   ```
   RHYSTICDB_TOPDECK_API_KEY=your-key-here
   ```

3. Make sure the local card database is filled (`uv run rhysticdb cards import`), since
   decklists are matched to cards by name.

## Commands (from `backend/`)

`python scripts/download_meta.py` (from the repository root) runs the usual sequence for Modern
and Pioneer: card data, archive import, TopDeck import if a key is set, archetypes.

```bash
uv run python -m rhysticdb.meta import-archive --format modern
uv run python -m rhysticdb.meta import-topdeck --format modern --days 60
uv run python -m rhysticdb.meta status
uv run python -m rhysticdb.meta suggest --collection 3      # 3 = the deck id in the URL, #/c/3
uv run python -m rhysticdb.meta evaluate --format modern
uv run python -m rhysticdb.meta archetypes --format modern
uv run python -m rhysticdb.meta winrates --format modern                # archetype table
uv run python -m rhysticdb.meta winrates --format modern --archetype 139 # its cards
```

- **import-topdeck** fetches completed tournaments in weekly chunks. TopDeck allows 5 searches
  a minute, so 60 days takes about 2 minutes. Re-running is safe: a tournament imported again
  replaces its old copy. It prints card names it couldn't match (new cards: run
  `bulk download oracle_cards` and `cards import` again) and any deck sections it didn't
  recognise. Options: `--min-players 32` skips small events, `--chunk-days` sets the window.
- **status** shows events, entries, decklists and matches per format.
- **suggest** ranks cards for one of your decks (its format must have imported decks):
  - *Synergy*: average NPMI of the deck's card pairs, -1 to 1 (how much more often than chance
    competitive decks play these cards together), and how many pairs we have data for.
  - *Suggested cards*: legal, non-basic cards in your colours, ranked by competitive fit and
    your deck's theme (`--theme`, 0 to 1, default 0.5; see "Competitive fit and theme" below),
    with the cards that pull each suggestion in.
  - *Compared with similar decks*: lands, average mana value and functional tags (removal,
    card draw...) where your deck is outside the typical range of its 25 most similar decks.
- **evaluate** runs the hide-cards test (on up to 2,000 test decks, `--max-test` to change): hide 3 cards from real decks and check whether the
  suggestions find them, against a "most popular cards" baseline. Any change to the
  recommender should improve these numbers. `--embeddings` adds the theme blends (25%, 50%,
  75%, theme only); `--unseen 0.1` treats a random 10% of cards as never played and hides only
  those (the niche-deck case, where co-occurrence can't help).

- **archetypes** groups the format's decklists into archetypes and stores them (about 45 s
  for pioneer, 2.5 min for modern). Run it again after importing new data. Options:
  `--merge-distance` (default 0.5; lower gives more, finer archetypes), `--min-cluster-size`.
- **winrates** prints archetype win rates (archetypes with at least `--min-games`, default 200),
  or with `--archetype ID` how that archetype's decks did with and without each card. Needs
  archetypes first.

## Archetypes

No source labels decks with archetypes, so `analysis/archetypes.py` finds them:

1. Each deck becomes a vector of its cards: copies (log scale) times how rare the card is
   (IDF), so staples like fetch lands count little. Basic lands are left out.
2. HDBSCAN finds dense groups of near-identical decks ("variants": pioneer has about 114) and
   leaves decks that fit nowhere unlabelled.
3. Variants close to each other are merged into archetypes (pioneer 46, modern 39).
4. Unlabelled decks join their nearest archetype when they are similar enough (cosine 0.5, or
   as similar as the archetype's own least typical decks). The rest stay "other" (5 to 8%).

Names are "{colours} {most typical spell} {playstyle}", for example "Selesnya Aven
Interrupter Midrange" (a second spell is added when two archetypes would share a name). They
come from the data only, so colourless decks such as Tron take the colour of their few
coloured spells. Archetype ids change on every rebuild; `archetypes --relabel` recomputes only
playstyles and names (seconds, ids kept).

### Playstyles

`analysis/playstyle.py`. No source labels decks Aggro or Control, so this is a rule of thumb.
Each archetype's averages per 60 cards (creatures, cheap spells, mana value, interaction, card
draw, ramp, burn, combo enablers, all from Scryfall Tagger tags tracked by id) are compared
with the format's other archetypes as z-scores:
- **Aggro**: creatures + cheap spells, low mana value; **Control**: interaction + card draw,
  few creatures; a score of 1.5 is needed, otherwise **Midrange**.
- **Ramp**: lots of ramp (mana dorks count half) and either a higher mana value or a very
  high ramp count.
- **Combo**: many combo enablers (rituals, cost reducers, reanimation, cascade, storm, free
  spells, alternate win conditions).

It gets most big archetypes right (Boros Energy Aggro, Psychic Frog Control, Breach Combo,
Tron Ramp, Living End Combo, Phoenix Combo, Azorius Control), but combo decks whose engine
isn't one of those enablers come out as Control or Midrange (Belcher, Neoform, Footfalls), and
Amulet Titan comes out Midrange. Fixing those needs combo data (Commander Spellbook). The
Suggestions tab also shows the user's own deck's playstyle, judged the same way. `notebooks/playstyles.ipynb` walks through the whole decision,
card by card and archetype by archetype.

In the app, the Suggestions tab shows the three closest archetypes (similarity 0 to 100%, and
"fits" when the deck is as similar as the archetype's own decks), plus the cards most decks of
the closest archetype play that yours doesn't. A niche deck full of cards no tournament deck
plays will be far from every archetype, which is the honest answer. `GET /api/meta/{format}/archetypes`
lists a format's archetypes.

## Win rates

`analysis/winrates.py`. Only Swiss rounds count (top-cut matches flatter the decks that reach
them), draws are half a win, and only matches where both decks belong to an archetype.

- **Archetype win rate**: raw record with a 95% Wilson interval, mirror matches left out.
- **Strength against the field**: a Bradley-Terry model (P(A beats B) = s_A / (s_A + s_B)),
  which accounts for who each archetype happened to face. Every archetype starts with 20
  virtual games at 50%, so small archetypes don't run off to extremes.
- **Matchups**: the raw head-to-head record pulled towards Bradley-Terry's prediction for the
  pair (a prior worth 10 games). The app lists best and worst matchups with 30+ games.
- **Cards within an archetype**: each deck's result compared with its archetype *in the same
  month*, then decks with the card against decks without it (pulled towards 0, worth 20
  games). The month matters: after a ban an archetype's win rate shifts, and the cards it
  played before and after would otherwise take the credit or the blame. Cards in under 5% or
  over 95% of the archetype's decks are skipped (nothing to compare).

Modern (40k matches): Nadu 58%, Breach 56%, Belcher 53%, Boros Energy 52% against the field.
These are from the archive (July 2024 to June 2025), so later bans aren't reflected.
API: `GET /api/meta/{format}/winrates` (table plus a matchup grid) and
`GET /api/meta/{format}/archetypes/{id}/cards`.

## Results on real data (Modern, July 2024 to June 2025)

53,280 decklists from 1,132 events. Hide-cards test, 3 hidden cards per deck, 10,643 test decks:

| method | found in top 10 | in top 25 | MRR |
|---|---|---|---|
| co-occurrence | 84% | 91% | 0.89 |
| most popular cards | 21% | 38% | 0.22 |

This flatters the method: Modern archetypes are stable and many players run near-identical
lists. Niche decks get weaker suggestions, especially when their cards never appear in the
imported decks (the Suggestions tab lists those). The theme side below is meant for that case.

## Competitive fit and theme (card embeddings)

`analysis/embeddings.py`. Co-occurrence alone pushes a niche deck towards what tournament decks
do: it suggested generic white staples (Werefox Bodyguard, Elvish Mystic) to a Cat deck and
Affinity artifacts to a Simic +1/+1 counters deck, and its Reduce gaps told the Cat deck to cut
Brimaz and Arahbo ("repeatable creature tokens") because tournament decks play fewer of them.

Every legal card now gets a content vector, what the card *is*: rules text (words and word
pairs, its own name replaced, reminder text dropped), types and creature types, keywords and
Scryfall Tagger tags, weighted by TF-IDF (rare features count more). Cards no tournament deck
plays get one too. Then:
- **Theme**: the average vector of the deck's spells. The Cat deck's reads "Cat, repeatable
  creature tokens, ..."; the Simic deck's "+1/+1 counters matter, evolve, ...".
- **Core cards**: the deck's most on-theme spells (cosine with the other spells' theme at least
  0.15 and half the best card's). A Reduce gap that is the theme (one of the theme's 10 heaviest
  tags, or mostly core cards, clearly more than the deck's spells overall) is not suggested as
  a cut: the tab lists it under "Your deck's theme" as a difference kept on purpose. In other
  Reduce lists core cards come last, marked "theme".
- **Suggestions** blend two rankings: competitive fit (average NPMI with your cards) and theme
  (cosine with your theme), each turned into log(N / rank) so the balance is fair: at 50/50 a
  card ranked 30th on both sides beats one ranked 1st and 2000th. A slider in the tab picks the
  balance: Competitive, Mostly competitive, Balanced (default), Mostly on theme, On theme.
  Competitive turns the theme protection off. Only cards within the deck's colours are
  suggested. Each card shows its rank on both sides ("competitive top 2%, theme top 0.5%") and
  the theme features it shares.

Hide-cards test (1,000 test decks, recall@10 = share of hidden cards found in the top 10):

| method | pioneer | modern | pioneer, never-played cards hidden |
|---|---|---|---|
| co-occurrence | 88% | 83% | 0% |
| 25% theme | 83% | 74% | 0% |
| 50% theme (default) | 59% | 51% | 0% |
| 75% theme | 11% | 13% | |
| theme only | 3% | 3% | 4% |
| most popular cards | 35% | 35% | 0% |
| item2vec (dropped) | 43% | 41% | 0.5% |

Read it this way: tournament decks follow the metagame, not a theme, so the more the theme
weighs, the less the test can reward it; at 50% it still beats "most popular" clearly. When
the hidden cards were never played, only the theme finds any. On real niche decks the
balanced setting mixes both (Cat deck: Elvish Mystic, Werefox Bodyguard and Kellan next to
Regal Caracal, Savai Sabertooth and Prowling Caracal; Goblins stays all Goblins).

Item2vec (co-play vectors from PPMI + truncated SVD, the linear-algebra form of word2vec, with
a ridge regression from content to predict vectors for unplayed cards) was tried first and
lost to plain NPMI on every test, so it was dropped.

Speed: building a format's model takes 15 to 20 s for 53k decks; the server does it in the
background at start-up and again whenever new data is imported. After that one analysis
takes about 0.4 s.

## The Suggestions tab

Top to bottom:
- **Balance slider** (top right): Competitive to On theme, see "Competitive fit and theme".
- **Deck analysis**: synergy (average NPMI of the deck's card pairs, -1 to 1), the share of
  pairs with data, the playstyle, the deck's theme (features, core cards, differences kept on
  purpose), and the closest archetype with its win rate, best and worst matchups and the
  cards its decks play that yours doesn't.
- **Top 5 suggestions**: the five measurements (lands, average mana value, tags) furthest
  outside the range of the 25 most similar distinct lists, per 60 cards. Each says
  "Reduce" or "Increase" and lists cards: for Reduce your own cards of that kind, least
  connected to the rest of the deck first (lowest average NPMI, core cards last), with
  -1 / Remove buttons; for Increase suggested cards of that kind, ranked like the suggestions,
  topped up from the similar lists. Five shown, the rest behind "Show more". Rows that are
  the deck's theme are skipped (unless the slider is on Competitive).
- **Mana base** (`analysis/mana.py`):
  - *Lands*: a line fitted on the format's tournament lists, per 60 cards: lands = a + b x
    average mana value + c x cheap card draw and ramp (mana value 2 or less). On pioneer it
    came out as 20.3 + 1.86 MV - 0.25 helpers, close to Frank Karsten's rule of thumb
    (19.59 + 1.90 MV - 0.28 helpers). Reduce/Increase when 2 or more off, with lands to cut
    (least connected first) or add.
  - *Coloured sources*: per colour, the most demanding spell (pips and mana value) sets how
    many lands of that colour are needed for a 90% chance to cast it on curve, on the play,
    given you hit your land drops (Karsten's method, exact hypergeometric maths; his tables
    also model mulligans, so they differ by a land at most). Only lands count; fetch lands for
    the basic types they find. When short: lands to add that make that colour and only your
    colours, and lands to cut (basics first).
  Shown as a row of tiles (lands, then one per colour): icon, title with a green check or a
  yellow up/down triangle, "you / target" in large type, then the explanation with the most
  demanding card highlighted (click for details). Lands to add or cut appear under the row.
- **Curve**: spells per mana value (1-drops, 2-drops...) are compared like tags and can appear
  in the top 5.
- **More cards that fit**: cards in your colours ranked by competitive fit and theme (the
  slider), with the cards of yours that pull each in, both ranks and the theme features it
  shares; a chip marks a card that also fills an Increase gap.
- All measurements, in a collapsed table.

Suggested cards show as images; the page's Show list / Show images button switches the
Suggestions tab between images and a list. The tab keeps its result per deck. After adding or
cutting a card from the tab itself, the result stays on screen (with current copy counts) and a
floating "Recalculate suggestions" button appears; switching tabs and back also recalculates
when the deck changed. A deck with no format, or a format without data, can be compared with any imported
format.

## What gets stored

Four tables, created automatically (`meta_events`, `meta_decks`, `meta_deck_cards`,
`meta_matches`). Records are the Swiss record when TopDeck gives it; top-cut matches are
flagged `is_playoff` so later win-rate work can leave them out.

## Attribution

TopDeck's API terms ask every project that uses the data to show a visible credit and a link
to TopDeck.gg. The commands print it; when this reaches the web UI, add
"Data provided by [TopDeck.gg](https://topdeck.gg)" wherever the data is shown.

## Known unknowns

TopDeck's docs don't spell out the per-card shape of their structured decklists, so the
importer accepts the likely shapes (`{"Mainboard": {"Card": {"count": 4}}}`, plain numbers,
or lists of `{name, count}`) plus text lists with `~~Mainboard~~` headers. If the first real
import reports many decks without lists, look at one raw response and adjust
`cards_from_deckobj` in `meta/importer.py`.

## Code map

| File | What it does |
|---|---|
| `meta/topdeck.py` | API client: key, 5-per-minute spacing, waits on 429 |
| `meta/decklistcache.py` | archive download (sparse git clone) and conversion |
| `meta/importer.py` | tournament JSON to tables; decklist parsing; `load_decks()` |
| `meta/schema.py` | the four tables |
| `meta/__main__.py` | the commands above |
| `analysis/features.py` | deck profile: curve, lands, average mana value, tag counts |
| `analysis/cooccurrence.py` | NPMI synergy, deck synergy score, card suggestions |
| `analysis/benchmark.py` | nearest similar decks and the gap report |
| `analysis/evaluate.py` | the hide-cards test (plus theme blends and never-played cards) |
| `analysis/embeddings.py` | card content vectors, deck theme, core cards, competitive/theme blend |
| `analysis/archetypes.py` | clustering into archetypes, naming, placing a deck among them |
| `analysis/winrates.py` | archetype, matchup and card win rates (Bradley-Terry, shrinkage) |
| `analysis/playstyle.py` | Aggro / Midrange / Control / Ramp / Combo from deck numbers |
| `analysis/mana.py` | land count formula and coloured sources (Karsten's method) |
| `analysis/model.py` | per-format model built once and cached; `analyse()` for the API |
| `api/analysis.py` | suggestions, archetypes, win rates, `/api/meta/status`, start-up warm-up |
| `frontend/js/views/suggestions.js` | the Suggestions tab |
