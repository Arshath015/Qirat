"""Replays of real chats that went wrong: a hedged karat then 'show me both', stock pieces that did not say what they are, a stock
quote that said photo stones were left out, and 'is 3 or 4 available?' answered with the same question again."""
from decimal import Decimal as D

from app.spec import rules
from tests.test_stock_choice_api import begin, client, options_message, say  # noqa: F401  (client is a fixture)

JW = {"Authorization": "Bearer test-token"}


def outs(v):
    return [m["body"] for m in v["messages"] if m["direction"] == "out"]


def test_a_hedged_karat_then_show_me_both_quotes_both_karats_instead_of_listing_stock(client):
    v = begin(client, "you got anything similar to this in rose gold ring, size 6, 1 carat diamond?")
    v = say(client, v, "maybe 18k or 14")
    v = say(client, v, "i like to see both, 18k and 14k prices")
    for _ in range(4):
        if v["waiting"] == "jeweller":
            break
        v = say(client, v, "Custom quote" if v["pending_fields"] == ["stock_choice"] else "yes")
    assert v["waiting"] == "jeweller" and not v["needs_person"], (v["pending_fields"], outs(v)[-2:])
    q = client.get("/api/jeweller/queue", headers=JW).json()["pending"]
    assert len(q) == 1 and q[0]["bundle"]["kind"] == "karats"
    detail = client.get(f"/api/jeweller/quotes/{q[0]['quote_id']}", headers=JW).json()
    assert sorted(o["label"] for o in detail["bundle"]["options"]) == ["14K", "18K"]
    assert not any("unconfirmed:karat" in o["flags"] for o in detail["bundle"]["options"])  # each option has its karat settled


def test_each_offered_stock_piece_says_its_karat_colour_weight_and_stones(client):
    v = say(client, begin(client, "18K rose gold ring size 12"), "Show me the stock options")
    opts = options_message(v)["options"]
    assert opts
    for o in opts:
        assert o["karat"] in (9, 14, 18, 21, 22, 24) and o["colour"] in ("rose", "yellow", "white") and float(o["weight_g"]) > 0
        assert isinstance(o["stones"], list)
    assert any(o["stones"] for o in opts)  # at least one piece lists its stones ("1 × diamond 0.5 ct")


def test_a_stock_quote_does_not_claim_the_pieces_own_stones_are_left_out(client):
    v = begin(client, "similar to this photo in rose gold, 18K, ring size 7")
    v = say(client, v, "Show me the stock options")
    opts = options_message(v)["options"]
    v = say(client, v, opts[0]["name"])
    for _ in range(3):
        if v["waiting"] == "jeweller":
            break
        v = say(client, v, "yes")
    q = client.get("/api/jeweller/queue", headers=JW).json()["pending"]
    if q:
        detail = client.get(f"/api/jeweller/quotes/{q[0]['quote_id']}", headers=JW).json()
        assert detail["quote"]["kind"] == "exact"
        assert not any("not included" in a for a in detail["quote"]["assumptions"]), detail["quote"]["assumptions"]
        assert "photo_side_stones_unpriced" not in detail["flags"]


def test_three_or_four_for_the_stone_size_is_understood_and_the_two_sizes_offered(client):
    v = begin(client, "a pink sapphire ring, 24K, rose gold")
    for _ in range(6):
        if "stone_carat" in v["pending_fields"]:
            break
        v = say(client, v, "I don't know my size, I will decide later" if "size" in v["pending_fields"] else "sapphire")
    assert "stone_carat" in v["pending_fields"], (v["pending_fields"], outs(v)[-2:])
    first = outs(v)[-1]
    v = say(client, v, "is 3 or 4 available?")
    last = outs(v)[-1]
    assert last != first and "3 or 4" in last and "which one" in last.lower(), outs(v)[-3:]
    assert [c["label"] for c in v["quick_replies"] if c["field"] == "stone_carat"] == ["3 ct", "4 ct"]
    assert "Sorry, I didn't catch that." not in outs(v)[-3:]
    v = say(client, v, "3 carat")
    assert "stone_carat" not in v["pending_fields"]


def test_reading_carat_candidates():
    assert rules.extract_size_alternatives(rules.prepare("is 3 or 4 available?")) == [D(3), D(4)]


def test_the_stock_pieces_are_introduced_with_a_warning_when_none_is_the_karat_or_colour_asked_for(client):
    v = begin(client, "similar to this rose gold ring in 24K, size 6")
    v = say(client, v, "Show me the stock options")
    texts = outs(v)
    note = next((b for b in texts if b.startswith("Please note")), None)
    assert note is not None, texts[-3:]
    assert "24K" in note and "custom piece" in note
    assert texts.index(note) < max(i for i, m in enumerate(v["messages"]) if m["kind"] == "stock_options")  # before the pieces


def test_no_warning_when_the_pieces_match_what_was_asked(client):
    v = begin(client, "18K rose gold ring size 12")
    v = say(client, v, "Show me the stock options")
    assert not any(b.startswith("Please note") for b in outs(v)), outs(v)[-3:]
