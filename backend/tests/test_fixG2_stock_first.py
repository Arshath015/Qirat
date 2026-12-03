"""'Just show me the available one, I will pick from that and see the size later': the stock pieces are shown without first
insisting on the ring size (chat glitch). If there is nothing to show, or they want custom, the questions come back."""
from tests.test_stock_choice_api import begin, client, options_message, say  # noqa: F401  (client is a fixture)

FIRST = "is there anything similar to this in rose gold under 7 to 8k?"


def test_request_to_show_the_collections_at_intake_shows_stock_before_asking_for_karat(client):
    v = begin(client, "I'm looking for a diamond ring, can you show the collections", stock_browse=True)
    assert v["pending_fields"] == ["stock_pick"], v["pending_fields"]
    assert options_message(v)["options"]
    assert "karat" not in v["messages"][-1]["body"].lower()


def test_asking_to_see_the_available_pieces_skips_the_size_question(client):
    v = begin(client, FIRST)
    assert "size" in " ".join(v["pending_fields"]) or v["pending_fields"]  # a required question is open
    v = say(client, v, "just show me the available one, i will pick from that and see the size later",
            stock_browse=True)
    assert v["pending_fields"] == ["stock_pick"], v["pending_fields"]
    opts = options_message(v)["options"]
    assert opts and all(o["sku"].startswith("SKU-") and o["price"] for o in opts)
    assert "ring size" not in v["messages"][-1]["body"].lower()


def test_the_customer_then_picks_a_piece_and_it_is_quoted_without_a_size(client):
    v = begin(client, FIRST)
    v = say(client, v, "show me the available ones, size later", stock_browse=True)
    pick = options_message(v)["options"][0]
    v = say(client, v, pick["name"])
    assert v["pending_fields"] == ["pick_confirm"]  # read back first
    v = say(client, v, "yes")
    assert v["pending_fields"] == [] and v["waiting"] == "jeweller", (v["pending_fields"], v["messages"][-1]["body"])
    queue = client.get("/api/jeweller/queue", headers={"Authorization": "Bearer test-token"}).json()["pending"]
    assert len(queue) == 1


def test_a_normal_answer_still_gets_the_next_question_and_custom_wording_cancels_the_shortcut(client):
    v = begin(client, FIRST)
    v = say(client, v, "make me a custom piece, show me a quote")
    assert v["pending_fields"] != ["stock_pick"]
