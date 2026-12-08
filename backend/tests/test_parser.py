from rhysticdb.decks.parser import parse_list


def names(result, board=None):
    return [(e.quantity, e.name) for e in result.entries if board is None or e.board == board]


def test_plain_and_x_and_no_quantity():
    r = parse_list("4 Lightning Bolt\n2x Counterspell\nBlack Lotus\n")
    assert names(r) == [(4, "Lightning Bolt"), (2, "Counterspell"), (1, "Black Lotus")]


def test_arena_format_with_headers():
    text = """About
Name Burn

Deck
4 Lightning Bolt (2X2) 117
20 Mountain (UNF) 238

Sideboard
2 Counterspell (MH2) 267
"""
    r = parse_list(text)
    assert names(r, "main") == [(4, "Lightning Bolt"), (20, "Mountain")]
    assert names(r, "side") == [(2, "Counterspell")]


def test_mtgo_blank_line_starts_sideboard():
    r = parse_list("4 Lightning Bolt\n20 Mountain\n\n3 Counterspell\n")
    assert names(r, "side") == [(3, "Counterspell")]


def test_sb_prefix_comments_foil_and_brackets():
    text = "# my deck\n// notes\n4 Lightning Bolt [M10]\n1 Black Lotus *F*\nSB: 2 Counterspell\n"
    r = parse_list(text)
    assert names(r, "main") == [(4, "Lightning Bolt"), (1, "Black Lotus")]
    assert names(r, "side") == [(2, "Counterspell")]


def test_split_card_names_are_not_comments():
    r = parse_list("2 Fire // Ice\n")
    assert names(r) == [(2, "Fire // Ice")]


def test_header_variants_and_maybeboard():
    r = parse_list(
        "Mainboard:\n4 Lightning Bolt\n// Sideboard\n1 Black Lotus\nMaybeboard\n1 Counterspell"
    )
    assert [e.board for e in r.entries] == ["main", "side", "maybe"]


def test_zero_quantity_is_an_error():
    r = parse_list("0 Lightning Bolt\n")
    assert r.entries == [] and r.errors == [(1, "0 Lightning Bolt")]
