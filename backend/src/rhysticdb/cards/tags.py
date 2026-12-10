"""Oracle tags from Scryfall Tagger (https://tagger.scryfall.com), from the `oracle_tags`
bulk file. Docs: https://scryfall.com/docs/api/tags

Each tag has a label ("spot removal"), parent tags ("removal") and the cards it applies to.
Following Scryfall's guidance:
  * tags are tracked by their stable `id`, never by label or slug (those can change);
  * individual tags can be hidden (see tag_prefs), e.g. if a tag is wrong or abusive;
  * the bulk file only has direct taggings, so parents are filled in through the hierarchy.

Scryfall has no field that says whether a tag is about gameplay. All oracle tags are
type "oracle", and many describe names, print cycles, errata or trivia rather than what a
card does. We hide those by default: the families in DEFAULT_HIDDEN (found by reading the
Dec 2026 data) plus every tag whose parents are *all* hidden. A tag with at least one
visible parent stays visible, so "cycle-checkland" (also under "dual land") is kept.
You can override any tag either way from the Tags tab.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable

from rhysticdb.db import get_state, set_state

# Non-functional tag families, by stable id (label kept only as a note for humans).
DEFAULT_HIDDEN = {
    # names, printings and product
    "5a0a0531-5462-477d-add9-886148c4413f": "card names (alliteration, eponymous...)",
    "1adda1a4-e23d-4212-a4da-58303a20e00c": "cycle (print cycles)",
    "79bfc75b-78e1-46ba-9527-3ebaff284aad": "draft signpost",
    "8a7328cb-d21a-436a-a311-f05dc09c2190": "staple with set's mechanic",
    "68640370-b77d-424a-8aea-6f9f381b9bef": "front-card",
    "05624436-1c03-4bec-bb46-ec16fa4c2234": "planeswalker deck face card",
    "7a001139-413c-475a-8f52-dfb8a3e2b7f6": "potentially black border",
    "1f17b570-e7c3-44d7-a215-04eaa50d7110": "face-commander",
    "18871a0d-8f9d-43de-baac-9a21301ec5c5": "alt-commander",
    "49afe081-433c-4a7f-89af-dea9eb90cd96": "pair-commander",
    # trivia, jokes, references
    "97dc6a1e-f6d5-46b6-afee-df9cd1c865c1": "meme",
    "09f131ae-a4fd-4036-9d73-6200f91772d2": "vanity card",
    "00ec9467-26d6-4a76-85cd-077b1c9ad606": "uninspired",
    "405cf235-37d9-4f6a-b857-7c5f4bf1e948": "fun ruling",
    "5c368f96-2e29-4d6b-930d-6cfc2af971d2": "dnd",
    "1cb782a5-b41d-46f0-a809-bd8080cff635": "card game reference",
    "75aa4c0c-697d-4711-adb7-109757e0e3a1": "references keyword",
    "bc363109-3735-4d44-9b0c-cb2d3ed14e7f": "un-design",
    "b8692339-8dbf-418c-87ae-b0767153f7f0": "usg-storyline-in-cards",
    "ddf357c2-aa39-411d-9ac4-a18336d7eefa": "tmp-storyline-in-cards",
    "501e710d-632e-4941-a2ec-aed2e39284f7": "sth-storyline-in-cards",
    "55e0c537-549c-4ecb-baf0-04154f921294": "exo-storyline-in-cards",
    "8cf42d01-54e3-4744-9966-ebab4bc57583": "wth-storyline-in-cards",
    # "only card that ..." trivia
    "32600fa3-0c49-439d-8ff0-900829cbfebc": "unique type line",
    "c9a63005-e834-46ec-a8ed-285fabca97eb": "unique mana cost",
    "fcd15513-add2-4370-89d7-9a55d89aa39d": "unique token",
    "3accba92-3869-496d-8161-6f3e686f208f": "unique noncreature token",
    "5a78cdf3-5741-4c64-8e25-2ce4b6c95aaa": "unique token type",
    "27c4dd2b-212b-4134-9283-61cfc6752c65": "unique protection",
    "43739069-dad0-42a4-9e79-8e22a2b98815": "unique doubler",
    "571f7d0a-3a0a-47f3-81f6-3005ad8f2a34": "unique keyword",
    "83df38ae-43e7-406b-99c5-331e96ffcdfe": "unique p/t",
    "c192781d-c365-487f-89ce-cd5e7e636c48": "unique enchant target",
    "cc912656-660a-46e8-8d31-782319006946": "unique counter",
    "d137110a-311d-4031-9312-6c7c8d3b1efc": "unique-type-exclusion",
    "f2d4c003-ec6f-42f8-a4e7-19708231d749": "unique cr reference",
    "4e5cf839-2ac9-46ff-92ce-6eec81ac8368": "named token",
    # rules history and templating
    "a48e9cf5-08eb-466f-9ace-3a66c4c6c69a": "type errata",
    "23d9aa9d-e895-475e-a756-8ede44b7ce61": "token errata",
    "4c2d9127-29b4-4c22-8454-771f59635c9a": "keyword errata",
    "f5053da2-1293-4041-a6c6-444a24a38688": "day zero errata",
    "c67b2b59-4158-4971-9c25-bbc52a3afa7f": "deprecated mechanics",
    "45ca71a0-f26d-4e50-b46e-48ce5a97d53c": "deprecated card types",
    "26bf5fc7-7518-4551-ab52-af0bc82569f4": "notorious templating",
    "3fc69510-af27-4ce7-be3e-1593b7596aa5": "old banish templating",
    "1ce9f29a-cda0-4744-b373-d50aaff05679": "rules nightmare",
    "aed3372a-124b-4a59-83ba-3a792b16f97a": "unnoted tracked information",
    # describes card structure, not what it does
    "e894517d-c9cc-48ea-bc05-7cd257c15155": "flavors of vanilla",
    "8e485937-d341-4c12-b929-ce1d3d18a116": "aesthetic counter",
    "4d7fc833-e0af-4022-b298-6a9c99a56ac1": "triggered ability",
    "acf78b42-a1d5-4829-bef0-69204f29e260": "activated ability",
}

# Too generic to be useful themselves, but their children are functional
# ("cast trigger-other", "death trigger"...): hide only the tag, not the family.
SELF_ONLY = {
    "4d7fc833-e0af-4022-b298-6a9c99a56ac1",  # triggered ability
    "acf78b42-a1d5-4829-bef0-69204f29e260",  # activated ability
}

STRONG_WEIGHTS = ("very_strong", "strong")
WEIGHT_ORDER = (
    "CASE ct.weight WHEN 'very_strong' THEN 0 WHEN 'strong' THEN 1 WHEN 'median' THEN 2 ELSE 3 END"
)


# Import ----------------------------------------------------------------------


def import_tags(
    conn: sqlite3.Connection, records: Iterable[dict], source_updated_at: str | None = None
) -> tuple[int, int]:
    """Replace all tags with the contents of an oracle_tags file. Returns (tags, taggings).
    Your hide/show choices (tag_prefs) are kept."""
    tags: dict[str, dict] = {}
    taggings: list[tuple] = []
    for t in records:
        if t.get("object") != "tag" or t.get("type", "oracle") != "oracle":
            continue
        tags[t["id"]] = t
        for g in t.get("taggings") or []:
            if g.get("oracle_id"):
                taggings.append((g["oracle_id"], t["id"], g.get("weight"), g.get("annotation")))

    closure = _closure({tid: t.get("parent_ids") or [] for tid, t in tags.items()})
    with conn:
        for table in ("tags", "card_tags", "tag_closure"):
            conn.execute(f"DELETE FROM {table}")
        conn.executemany(
            "INSERT INTO tags (id, label, description, uri, parent_ids) VALUES (?, ?, ?, ?, ?)",
            [
                (
                    tid,
                    t["label"],
                    t.get("description") or "",
                    t.get("uri"),
                    json.dumps(t.get("parent_ids") or []),
                )
                for tid, t in tags.items()
            ],  # fmt: skip
        )
        conn.executemany(
            "INSERT OR IGNORE INTO card_tags (oracle_id, tag_id, weight, annotation) "
            "VALUES (?, ?, ?, ?)",
            taggings,
        )
        conn.executemany(
            "INSERT INTO tag_closure VALUES (?, ?, ?)",
            [(tid, anc, depth) for tid, pairs in closure.items() for anc, depth in pairs],
        )
        recompute_hidden(conn)
        set_state(conn, "tags_source_updated_at", source_updated_at)
        set_state(conn, "tags_count", str(len(tags)))
    return len(tags), len(taggings)


def _closure(parents: dict[str, list[str]]) -> dict[str, list[tuple[str, int]]]:
    """For every tag: itself (depth 0) and all ancestors with their shortest distance.
    The graph allows several parents; the visited set also guards against cycles."""
    out = {}
    for tid in parents:
        best = {tid: 0}
        frontier = [tid]
        depth = 0
        while frontier:
            depth += 1
            nxt = []
            for cur in frontier:
                for parent in parents.get(cur, []):
                    if parent in parents and parent not in best:
                        best[parent] = depth
                        nxt.append(parent)
            frontier = nxt
        out[tid] = list(best.items())
    return out


# Visibility ------------------------------------------------------------------


def _effective_hidden(parents: dict[str, list[str]], prefs: dict[str, bool]) -> set[str]:
    """A tag is hidden if you hid it, or it's a default-hidden family you didn't unhide,
    or (with no choice of its own) all of its parents hide their children."""
    memo: dict[str, bool] = {}

    def hides_children(tid: str, path: frozenset) -> bool:
        if tid in SELF_ONLY and tid not in prefs:
            return False
        return hidden(tid, path)

    def hidden(tid: str, path: frozenset) -> bool:
        if tid in memo:
            return memo[tid]
        if tid in prefs:
            result = prefs[tid]
        elif tid in DEFAULT_HIDDEN:
            result = True
        else:
            ps = [p for p in parents.get(tid, []) if p in parents and p not in path]
            result = bool(ps) and all(hides_children(p, path | {tid}) for p in ps)
        memo[tid] = result
        return result

    return {tid for tid in parents if hidden(tid, frozenset())}


def recompute_hidden(conn: sqlite3.Connection) -> None:
    parents = {
        r["id"]: json.loads(r["parent_ids"] or "[]")
        for r in conn.execute("SELECT id, parent_ids FROM tags")
    }
    prefs = {r["tag_id"]: bool(r["hidden"]) for r in conn.execute("SELECT * FROM tag_prefs")}
    hidden = _effective_hidden(parents, prefs)
    conn.execute("UPDATE tags SET hidden = 0")
    conn.executemany("UPDATE tags SET hidden = 1 WHERE id = ?", [(t,) for t in hidden])


def set_visibility(conn: sqlite3.Connection, tag_id: str, hidden: bool | None) -> dict:
    """hidden=True/False stores your choice; None goes back to the default."""
    if conn.execute("SELECT 1 FROM tags WHERE id = ?", (tag_id,)).fetchone() is None:
        raise KeyError(tag_id)
    with conn:
        if hidden is None:
            conn.execute("DELETE FROM tag_prefs WHERE tag_id = ?", (tag_id,))
        else:
            conn.execute(
                "INSERT INTO tag_prefs (tag_id, hidden) VALUES (?, ?) "
                "ON CONFLICT(tag_id) DO UPDATE SET hidden = excluded.hidden",
                (tag_id, int(hidden)),
            )
        recompute_hidden(conn)
    return tag_info(conn, tag_id)


def tag_info(conn: sqlite3.Connection, tag_id: str) -> dict:
    row = conn.execute(
        "SELECT t.*, p.hidden AS pref FROM tags t LEFT JOIN tag_prefs p ON p.tag_id = t.id "
        "WHERE t.id = ?",
        (tag_id,),
    ).fetchone()
    return _describe(row)


def _describe(row: sqlite3.Row) -> dict:
    d = {k: row[k] for k in ("id", "label", "description", "uri")}
    d["hidden"] = bool(row["hidden"])
    pref = row["pref"]
    if pref is not None:
        d["reason"] = "you hid it" if pref else "you chose to show it"
    elif row["id"] in DEFAULT_HIDDEN:
        d["reason"] = "hidden by default (not about what the card does)"
    elif row["hidden"]:
        d["reason"] = "all its parent tags are hidden"
    else:
        d["reason"] = None
    d["choice"] = None if pref is None else ("hidden" if pref else "shown")
    return d


def visibility_overview(conn: sqlite3.Connection) -> list[dict]:
    """Tags with a hide/show decision of their own (yours or a default), with how many
    tags each one hides in total, for the "manage hidden tags" panel."""
    ids = set(DEFAULT_HIDDEN) | {r["tag_id"] for r in conn.execute("SELECT tag_id FROM tag_prefs")}
    out = []
    for tid in ids:
        row = conn.execute(
            "SELECT t.*, p.hidden AS pref FROM tags t LEFT JOIN tag_prefs p ON p.tag_id = t.id "
            "WHERE t.id = ?",
            (tid,),
        ).fetchone()
        if row is None:
            continue  # a default family that no longer exists in the data
        d = _describe(row)
        d["default_hidden"] = tid in DEFAULT_HIDDEN
        d["hides"] = conn.execute(
            "SELECT COUNT(*) FROM tag_closure tc JOIN tags t ON t.id = tc.tag_id "
            "WHERE tc.ancestor_id = ? AND t.hidden = 1",
            (tid,),
        ).fetchone()[0]
        out.append(d)
    return sorted(out, key=lambda d: (d["choice"] is None, not d["hidden"], d["label"]))


# Queries ---------------------------------------------------------------------


def tags_available(conn: sqlite3.Connection) -> bool:
    return conn.execute("SELECT 1 FROM tags LIMIT 1").fetchone() is not None


def status(conn: sqlite3.Connection) -> dict:
    hidden = conn.execute("SELECT COUNT(*) FROM tags WHERE hidden = 1").fetchone()[0]
    return {
        "count": int(get_state(conn, "tags_count") or 0),
        "hidden": hidden,
        "source_updated_at": get_state(conn, "tags_source_updated_at"),
    }


def card_tags(conn: sqlite3.Connection, oracle_id: str, include_hidden: bool = False) -> list[dict]:
    rows = conn.execute(
        f"""SELECT t.id, t.label, t.description, t.uri, t.hidden, ct.weight, ct.annotation
            FROM card_tags ct JOIN tags t ON t.id = ct.tag_id
            WHERE ct.oracle_id = ? AND (? OR t.hidden = 0)
            ORDER BY {WEIGHT_ORDER}, t.label""",
        (oracle_id, include_hidden),
    ).fetchall()
    return [{**dict(r), "hidden": bool(r["hidden"])} for r in rows]


def collection_breakdown(
    conn: sqlite3.Connection,
    collection_id: int,
    boards: Iterable[str] = ("main",),
    rollup: bool = True,
    include_hidden: bool = False,
) -> dict:
    """Tags of the cards in a collection, most common first.

    rollup=True also counts a card under every ancestor of its tags, so "spot removal"
    cards show up under "removal" too (Scryfall's bulk data only has direct taggings).
    `direct` says whether at least one card carries the tag itself; `strong` on a card
    means the tagging weight is strong/very_strong (the card is a prime example).
    """
    boards = list(boards)
    marks = ",".join("?" * len(boards))
    deck = conn.execute(
        f"""SELECT cc.oracle_id, c.name, c.image_normal, c.image_back, SUM(cc.quantity) AS qty
            FROM collection_cards cc LEFT JOIN cards c ON c.oracle_id = cc.oracle_id
            WHERE cc.collection_id = ? AND cc.board IN ({marks})
            GROUP BY cc.oracle_id""",
        (collection_id, *boards),
    ).fetchall()
    cards = {r["oracle_id"]: dict(r) for r in deck}
    total_copies = sum(c["qty"] for c in cards.values())

    depth_filter = "" if rollup else "AND tc.depth = 0"
    rows = conn.execute(
        f"""SELECT tc.ancestor_id AS tag_id, ct.oracle_id, MIN(tc.depth) AS depth,
                   MAX(CASE WHEN tc.depth = 0 AND ct.weight IN ('very_strong', 'strong')
                       THEN 1 ELSE 0 END) AS strong
            FROM collection_cards cc
            JOIN card_tags ct ON ct.oracle_id = cc.oracle_id
            JOIN tag_closure tc ON tc.tag_id = ct.tag_id
            JOIN tags child ON child.id = ct.tag_id
            WHERE cc.collection_id = ? AND cc.board IN ({marks}) {depth_filter}
              AND (? OR child.hidden = 0)
            GROUP BY tc.ancestor_id, ct.oracle_id""",
        (collection_id, *boards, include_hidden),
    ).fetchall()

    tag_ids = list({r["tag_id"] for r in rows})
    info = {}
    for i in range(0, len(tag_ids), 500):
        chunk = tag_ids[i : i + 500]
        q = (
            "SELECT t.*, p.hidden AS pref FROM tags t LEFT JOIN tag_prefs p ON p.tag_id = t.id "
            f"WHERE t.id IN ({','.join('?' * len(chunk))})"
        )
        for t in conn.execute(q, chunk):
            info[t["id"]] = _describe(t)

    grouped: dict[str, dict] = {}
    tagged_cards: set[str] = set()
    for r in rows:
        t = info.get(r["tag_id"])
        if t is None or (t["hidden"] and not include_hidden):
            continue
        g = grouped.setdefault(t["id"], {**t, "direct": False, "copies": 0, "cards": []})
        card = cards[r["oracle_id"]]
        g["cards"].append({"oracle_id": r["oracle_id"], "name": card["name"],
                           "image_normal": card["image_normal"], "image_back": card["image_back"],
                           "quantity": card["qty"],
                           "direct": r["depth"] == 0, "strong": bool(r["strong"])})  # fmt: skip
        g["copies"] += card["qty"]
        g["direct"] |= r["depth"] == 0
        tagged_cards.add(r["oracle_id"])

    tags = sorted(grouped.values(), key=lambda g: (-g["copies"], -len(g["cards"]), g["label"]))
    for g in tags:
        g["cards"].sort(key=lambda c: (not c["strong"], -c["quantity"], c["name"] or ""))
        g["share"] = g["copies"] / total_copies if total_copies else 0
    untagged = sorted(
        ({"oracle_id": o, "name": c["name"], "quantity": c["qty"]}
         for o, c in cards.items() if o not in tagged_cards),
        key=lambda c: c["name"] or "",
    )  # fmt: skip
    return {
        "available": tags_available(conn),
        "boards": boards,
        "rollup": rollup,
        "total_copies": total_copies,
        "tags": tags,
        "untagged": untagged,
    }
