from rhysticdb.cards.repo import autocomplete, find_by_name, get_card, name_key, status, suggest


def test_name_key_normalization():
    assert name_key("Æther Vial") == "aether vial"
    assert name_key("Lim-Dûl the Necromancer") == "lim-dul the necromancer"
    assert name_key("Fire/Ice") == name_key("Fire // Ice") == "fire // ice"
    assert name_key("  Urza’s Saga ") == "urza's saga"


def test_import_skips_tokens_and_indexes_faces(conn):
    assert status(conn)["count"] == 9  # token excluded
    assert find_by_name(conn, "Goblin") is None
    assert find_by_name(conn, "Delver of Secrets") == "delver"
    assert find_by_name(conn, "insectile aberration") == "delver"
    assert find_by_name(conn, "Fire/Ice") == "fireice"
    assert find_by_name(conn, "Aether Vial") == "vial"


def test_double_faced_card_uses_front_image(conn):
    assert get_card(conn, "delver")["image_normal"] == "https://img/delver-front.jpg"
    assert get_card(conn, "delver")["image_back"] == "https://img/delver-back.jpg"
    assert get_card(conn, "fireice")["image_back"] is None  # split cards are one image


def test_suggest_and_autocomplete(conn):
    assert suggest(conn, "Lightening Bolt") == ["Lightning Bolt"]
    assert [c["name"] for c in autocomplete(conn, "bolt")] == ["Lightning Bolt"]
    assert autocomplete(conn, "co")[0]["name"] == "Counterspell"  # prefix match first


def test_double_faced_card_gets_colors_from_faces(conn):
    assert get_card(conn, "delver")["colors"] == ["U"]


def test_autocomplete_ignores_spaces_and_punctuation(conn):
    first = lambda q: autocomplete(conn, q)[0]["name"]  # noqa: E731
    assert first("lightningbolt") == "Lightning Bolt"
    assert first("lightning-bolt") == "Lightning Bolt"
    assert first("fire ice") == "Fire // Ice"
    assert first("aethervi") == "Æther Vial"
    assert first("delver'of").startswith("Delver of Secrets")
