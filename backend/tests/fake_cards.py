"""A handful of Scryfall-shaped oracle cards covering the tricky cases."""


def _card(oracle_id, name, type_line, legal=(), banned=(), restricted=(), **extra):
    formats = ["standard", "pioneer", "modern", "legacy", "vintage", "pauper", "premodern"]
    legalities = {f: "not_legal" for f in formats}
    legalities.update({f: "legal" for f in legal})
    legalities.update({f: "banned" for f in banned})
    legalities.update({f: "restricted" for f in restricted})
    card = {
        "object": "card",
        "oracle_id": oracle_id,
        "name": name,
        "layout": "normal",
        "type_line": type_line,
        "mana_cost": extra.pop("mana_cost", ""),
        "cmc": extra.pop("cmc", 0),
        "oracle_text": extra.pop("oracle_text", ""),
        "colors": extra.get("colors", []),
        "color_identity": extra.pop("color_identity", extra.pop("colors", [])),
        "keywords": [],
        "legalities": legalities,
        "image_uris": {
            "normal": f"https://img/{oracle_id}.jpg",
            "small": f"https://img/s{oracle_id}.jpg",
        },
        "set_name": "Test Set",
        "rarity": "common",
        "artist": "Someone",
    }
    card.update(extra)
    return card


BOLT = _card(
    "bolt",
    "Lightning Bolt",
    "Instant",
    legal=("modern", "legacy", "vintage", "pauper"),
    mana_cost="{R}",
    cmc=1,
    colors=["R"],
)
MOUNTAIN = _card(
    "mountain",
    "Mountain",
    "Basic Land — Mountain",
    legal=("standard", "pioneer", "modern", "legacy", "vintage", "pauper"),
)
COUNTERSPELL = _card(
    "cspell",
    "Counterspell",
    "Instant",
    legal=("legacy", "vintage", "pauper"),
    mana_cost="{U}{U}",
    cmc=2,
    colors=["U"],
)
LOTUS = _card("lotus", "Black Lotus", "Artifact", banned=("legacy",), restricted=("vintage",))
RATS = _card(
    "rats",
    "Relentless Rats",
    "Creature — Rat",
    legal=("modern", "legacy"),
    oracle_text="A deck can have any number of cards named Relentless Rats.",
    cmc=3,
)
DWARVES = _card(
    "dwarves",
    "Seven Dwarves",
    "Creature — Dwarf",
    legal=("modern", "legacy"),
    oracle_text="A deck can have up to seven cards named Seven Dwarves.",
    cmc=2,
)
VIAL = _card("vial", "Æther Vial", "Artifact", legal=("modern", "legacy", "vintage"), cmc=1)
DELVER = _card(
    "delver",
    "Delver of Secrets // Insectile Aberration",
    "Creature — Human Wizard // Creature — Human Insect",
    legal=("modern", "legacy", "vintage", "pauper"),
    image_uris=None,  # real double-faced cards only have images and colors on their faces
    colors=None,
    layout="transform",
    cmc=1,
    card_faces=[
        {
            "name": "Delver of Secrets",
            "colors": ["U"],
            "mana_cost": "{U}",
            "oracle_text": "Front",
            "image_uris": {"normal": "https://img/delver-front.jpg"},
        },
        {
            "name": "Insectile Aberration",
            "mana_cost": "",
            "oracle_text": "Flying",
            "image_uris": {"normal": "https://img/delver-back.jpg"},
        },
    ],
)
FIRE_ICE = _card(
    "fireice",
    "Fire // Ice",
    "Instant // Instant",
    legal=("modern", "legacy"),
    layout="split",
    card_faces=[{"name": "Fire"}, {"name": "Ice"}],
    cmc=4,
)
TOKEN = _card("goblintoken", "Goblin", "Token Creature — Goblin", layout="token")

ALL = [BOLT, MOUNTAIN, COUNTERSPELL, LOTUS, RATS, DWARVES, VIAL, DELVER, FIRE_ICE, TOKEN]


def _tag(tid, label, parents=(), cards=(), very_strong=(), annotation=None):
    taggings = [{"oracle_id": c, "weight": "median"} for c in cards]
    taggings += [{"oracle_id": c, "weight": "very_strong"} for c in very_strong]
    if annotation:
        taggings[0]["annotation"] = annotation
    return {
        "object": "tag",
        "id": tid,
        "label": label,
        "slug": label,
        "type": "oracle",
        "uri": f"https://tagger.scryfall.com/tags/card/{label}",
        "description": None,  # nullable, like most real tags
        "parent_ids": list(parents),
        "child_ids": [],
        "aliases": None,
        "taggings": taggings,
    }


CARD_NAMES = "5a0a0531-5462-477d-add9-886148c4413f"  # real ids of default-hidden families
CYCLE = "1adda1a4-e23d-4212-a4da-58303a20e00c"
MEME = "97dc6a1e-f6d5-46b6-afee-df9cd1c865c1"
TRIGGERED = "4d7fc833-e0af-4022-b298-6a9c99a56ac1"

# Shaped like the real oracle_tags file (Dec 2026): a hierarchy with multiple parents.
TAGS = [
    _tag("t-interaction", "interaction"),
    _tag("t-removal", "removal"),
    _tag("t-spot", "spot removal", parents=["t-removal", "t-interaction"], cards=["bolt"]),
    _tag("t-burn", "burn any", very_strong=["bolt"]),
    _tag("t-counter", "counterspell", parents=["t-interaction"], cards=["cspell"],
         annotation="Hard counter"),
    _tag("t-draw", "draw"),  # no direct cards, like the real "draw" tag
    _tag("t-cantrip", "cantrip", parents=["t-draw"], cards=["delver"]),
    # non-functional families (hidden by default) and their children
    _tag(CARD_NAMES, "card names"),
    _tag("t-allit", "alliteration", parents=[CARD_NAMES], cards=["bolt"]),
    _tag(CYCLE, "cycle"),
    _tag("t-boon", "cycle-lea-boon", parents=[CYCLE], cards=["bolt"]),
    _tag("t-dual", "dual land"),
    _tag("t-check", "cycle-checkland", parents=[CYCLE, "t-dual"], cards=["fireice"]),
    _tag(MEME, "meme", cards=["bolt"]),
    _tag(TRIGGERED, "triggered ability", cards=["delver"]),
    _tag("t-cast-trig", "cast trigger-other", parents=[TRIGGERED], cards=["cspell"]),
    _tag("t-loop-a", "loop a", parents=["t-loop-b"], cards=["rats"]),  # defensive: a cycle
    _tag("t-loop-b", "loop b", parents=["t-loop-a"]),
]  # fmt: skip
