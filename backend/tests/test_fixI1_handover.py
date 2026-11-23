"""A case that cannot be priced because the customer never settled a required detail is handed to the jeweller, and the customer is
told so (chat showed 'a jeweller is checking your quote' when no quote existed, and nothing appeared for approval)."""
from app.planner import stock_choice
from tests.test_stock_choice_api import begin, client, say  # noqa: F401  (client is a fixture)

JW = {"Authorization": "Bearer test-token"}


def outs(v):
    return [m["body"] for m in v["messages"] if m["direction"] == "out"]


def test_asking_to_see_both_options_and_the_price_is_a_request_to_see_stock():
    for text in ("give both the option, let me check the price and then proceed", "show me both options", "let me see the prices first"):
        assert stock_choice.wants_stock_first(text), text
    assert not stock_choice.wants_stock_first("make me a custom piece and check the price")


def test_the_customer_is_told_the_jeweller_will_contact_them_and_it_shows_under_needs_attention(client):
    v = begin(client, "is there anything similar to this in rose gold?")
    for reply in ("hmm", "not really", "dunno", "whatever", "idk"):
        v = say(client, v, reply)
        if v["waiting"] == "jeweller":
            break
    assert v["waiting"] == "jeweller" and v["needs_person"] is True
    assert any("asked the jeweller to contact you" in b for b in outs(v)), outs(v)[-3:]
    att = client.get("/api/jeweller/queue", headers=JW).json()["needs_attention"]
    assert len(att) == 1 and att[0]["case_id"] == v["case_id"]


def test_a_normal_pending_quote_is_not_flagged_as_needing_a_person(client):
    v = begin(client, "18K rose gold ring size 12")
    v = say(client, v, "Custom quote")
    assert v["needs_person"] is False


def test_the_reported_chat_shows_stock_prices_instead_of_stalling(client):
    v = begin(client, "is there anything similar to this in rose gold ring?")
    v = say(client, v, "maybe 9 or even 18 is fine")
    assert "9K or 18K" in outs(v)[-1] or "9K" in outs(v)[-1]
    v = say(client, v, "give both the option, let me check the price and then proceed")
    shown = v["pending_fields"] == ["stock_pick"] or any(m["kind"] == "stock_options" for m in v["messages"])
    asked_again = v["waiting"] == "customer" and "karat" in v["pending_fields"]  # nothing close in stock: the open question once more
    assert shown or asked_again, (v["pending_fields"], outs(v)[-2:])
    assert v["waiting"] == "customer" and not v["needs_person"]
