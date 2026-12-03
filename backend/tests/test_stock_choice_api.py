"""The stock options reach the CUSTOMER: real catalog photo and exact price for each piece, through the customer API."""
import json
from datetime import datetime
from decimal import Decimal as D

from app.messages.greetings import strip_greeting
import pytest
from fastapi.testclient import TestClient

from app.api.main import create_app
from app.config import Settings
from app.db.base import make_session_factory
from app.db.models import Case
from app.llm.fake import FakeLLM
from app.seed import seed
from tests.test_api import JW

NOW = datetime(2026, 11, 15, 12, 0)
REQUEST = "18K rose gold ring size 12"


@pytest.fixture
def client(tmp_path):
    settings = Settings(database_url=f"sqlite:///{tmp_path / 'api.db'}", media_dir=str(tmp_path / "media"), jeweller_token="test-token",
                        llm_provider="fake", stock_choice_enabled=True)
    semantic = {"stock_browse": False}
    app = create_app(settings, clock=lambda: NOW, llm=FakeLLM(
        lambda _system, _user: json.dumps({"stock_browse": semantic["stock_browse"]})
    ))
    app.state.test_semantic = semantic
    with make_session_factory(app.state.engine).begin() as s:
        seed(s, NOW)
    with TestClient(app) as c:
        c.app = app
        yield c


def begin(client, text=REQUEST, *, stock_browse=False, **extra):
    settings = client.app.state.settings
    if stock_browse:
        client.app.state.settings = settings.model_copy(update={"llm_provider": "groq"})
        client.app.state.test_semantic["stock_browse"] = True
    r = client.post("/api/cases", data={"text": text, **extra})
    client.app.state.settings = settings
    client.app.state.test_semantic["stock_browse"] = False
    assert r.status_code == 200, r.text
    return r.json()


def say(client, case, text, *, stock_browse=False):
    settings = client.app.state.settings
    if stock_browse:
        client.app.state.settings = settings.model_copy(update={"llm_provider": "groq"})
        client.app.state.test_semantic["stock_browse"] = True
    r = client.post(f"/api/cases/{case['case_id']}/reply", data={"text": text}, headers={"X-Case-Token": case["access_token"]})
    client.app.state.settings = settings
    client.app.state.test_semantic["stock_browse"] = False
    assert r.status_code == 200, r.text
    return {**r.json(), "access_token": case["access_token"]}


def options_message(view):
    return next(m for m in view["messages"] if m["kind"] == "stock_options")


def test_the_customer_is_asked_with_three_chips_through_the_api(client):
    v = begin(client)
    assert v["pending_fields"] == ["stock_choice"] and v["waiting"] == "customer"
    assert [c["label"] for c in v["quick_replies"]] == ["Stock options", "Custom quote", "Both"]
    response = strip_greeting(v["messages"][-1]["body"])
    assert "ring size." in response
    assert "We have some similar pieces in stock" in response


def test_asking_for_stock_options_shows_each_piece_with_its_photo_and_exact_price(client):
    v = say(client, begin(client), "Show me the stock options", stock_browse=True)
    opts = options_message(v)["options"]
    # REQUEST states karat and colour outright ("18K rose gold"): only pieces with both are offered, all on one page
    assert len(opts) == 8 and v["pending_fields"] == ["stock_pick"]
    for o in opts:
        assert o["name"] and o["currency"] == "AED" and o["price"] and o["sku"].startswith("SKU-")
        r = client.get(o["image_url"])  # the photo loads with no token: it is catalog data, not a customer upload
        assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and r.content[:3] == b"\xff\xd8\xff"
    chips = [c["label"] for c in v["quick_replies"]]
    assert chips[:len(opts)] == [o["name"] for o in opts] and chips[-1] == "None of these"
    assert "Show more options" not in chips  # all the 18K rose gold pieces fit on this page


def test_stock_options_respect_the_customers_budget(client):
    v = begin(client, "18K diamond ring under AED 7,000")
    v = say(client, v, "show me what you have under that budget", stock_browse=True)

    opts = options_message(v)["options"]
    assert opts
    assert all(D(option["price"]) <= D("7000") for option in opts)
    assert all("diamond" in " ".join(option["stones"]).lower() for option in opts)


def test_no_over_budget_piece_is_shown_when_none_fit(client):
    v = begin(client, "18K diamond ring under AED 500")
    v = say(client, v, "show me what you have under that budget", stock_browse=True)

    assert not any(m["kind"] == "stock_options" for m in v["messages"])
    assert any("within your budget" in m["body"].lower() for m in v["messages"])


def test_repeating_the_diamond_filter_gets_a_relevant_response(client):
    v = begin(client, "18K diamond ring under AED 7,000")
    v = say(client, v, "show me what you have under that budget", stock_browse=True)
    with make_session_factory(client.app.state.engine).begin() as session:
        case = session.get(Case, v["case_id"])
        state = dict(case.state_json)
        state["stock_options"] = [
            *state["stock_options"],
            {"sku": "SKU-1001", "name_en": "Rose gold solitaire ring", "name_ar": "خاتم سوليتير",
             "total": "7164.94", "score": 0.9, "reliable": False, "reasons": [], "image_path": None,
             "karat": 18, "colour": "rose", "stones": ["diamond"]},
        ]
        case.state_json = state
    v = say(client, v, "can you show me only the diamond rings?", stock_browse=True)

    assert v["pending_fields"] == ["stock_pick"]
    latest = next(m for m in reversed(v["messages"]) if m["kind"] == "stock_options")
    assert latest["options"]
    assert all(D(option["price"]) <= D("7000") for option in latest["options"])
    assert all("diamond" in " ".join(option["stones"]).lower() for option in latest["options"])


def test_dissatisfied_customer_is_asked_before_more_matching_options_are_shown(client):
    v = begin(client, "I'm looking for a diamond ring")
    v = say(client, v, "show me the stock options", stock_browse=True)
    first_page = next(m for m in reversed(v["messages"]) if m["kind"] == "stock_options")["options"]
    first_skus = {option["sku"] for option in first_page}
    assert "Show more options" in [chip["label"] for chip in v["quick_replies"]]

    v = say(client, v, "these don't seem right")
    assert v["pending_fields"] == ["stock_more_confirmation"], v["messages"][-2:]
    assert "would you like" in v["messages"][-1]["body"].lower()
    assert sum(m["kind"] == "stock_options" for m in v["messages"]) == 1
    assert [chip["label"] for chip in v["quick_replies"]] == ["Show more matching options", "Keep these"]

    v = say(client, v, "yes")
    next_page = next(m for m in reversed(v["messages"]) if m["kind"] == "stock_options")["options"]
    assert first_skus.isdisjoint(option["sku"] for option in next_page)
    assert all("diamond" in " ".join(option["stones"]).lower() for option in next_page)


def test_customer_can_decline_more_options_and_keep_the_current_choices(client):
    v = begin(client, "I'm looking for a diamond ring")
    v = say(client, v, "show me the stock options", stock_browse=True)
    v = say(client, v, "these don't seem right")
    v = say(client, v, "no")

    assert v["pending_fields"] == ["stock_pick"]
    assert sum(m["kind"] == "stock_options" for m in v["messages"]) == 1
    assert "take your time" in v["messages"][-1]["body"].lower()


def test_diamond_ring_collection_shows_exact_structures_first_and_can_browse_more(client):
    v = begin(client, "I'm looking for a diamond ring, can you show me your collections", stock_browse=True)
    pages = [m for m in v["messages"] if m["kind"] == "stock_options"]
    first_page = pages[-1]["options"]
    assert len(first_page) == 10
    assert all("diamond" in " ".join(option["stones"]).lower() for option in first_page)
    assert not any("band" in option["name"].lower() for option in first_page[:3])
    assert "Show more options" in [chip["label"] for chip in v["quick_replies"]]

    v = say(client, v, "these all you got?")
    pages = [m for m in v["messages"] if m["kind"] == "stock_options"]
    second_page = pages[-1]["options"]
    assert len(pages) == 2
    assert {option["sku"] for option in first_page}.isdisjoint(option["sku"] for option in second_page)
    assert v["pending_fields"] == ["stock_pick"]


def test_stock_picker_controls_take_priority_over_a_stale_size_prompt(client):
    v = say(client, begin(client), "Show me the stock options", stock_browse=True)
    with make_session_factory(client.app.state.engine).begin() as session:
        case = session.get(Case, v["case_id"])
        state = dict(case.state_json)
        state["pending_fields"] = ["size"]
        case.state_json = state

    refreshed = client.get(f"/api/cases/{v['case_id']}", headers={"X-Case-Token": v["access_token"]}).json()
    assert refreshed["pending_fields"] == ["stock_pick"]
    assert "Help me find my size" not in [chip["label"] for chip in refreshed["quick_replies"]]
    assert [chip["label"] for chip in refreshed["quick_replies"]][-1] == "None of these"


def test_repeating_the_selected_karat_and_design_keeps_the_open_size_question(client):
    v = begin(client, "is there anything similar to this bangle in rose gold under 7 to 8k?")
    assert v["status"] != "needs_attention", v
    v = say(client, v, "just show me the available one, i will pick from that and see the size later",
             stock_browse=True)
    assert v["pending_fields"] == ["stock_pick"], (v["status"], v["messages"][-2:])
    choices = options_message(v)["options"]
    chosen_index = next(i for i, choice in enumerate(choices[:3]) if "bangle" in choice["name"].lower())
    chosen = choices[chosen_index]
    ordinal = ("first", "second", "third")[chosen_index]
    v = say(client, v, chosen["name"])
    assert v["pending_fields"] == ["pick_confirm"]

    with make_session_factory(client.app.state.engine).begin() as session:
        case = session.get(Case, v["case_id"])
        state = dict(case.state_json)
        state["photo_note_colour"] = "two_tone"
        case.state_json = state
    v = say(client, v, "but I prefer 24K")
    assert v["pending_fields"] == ["budget_range"], v["pending_fields"]
    v = say(client, v, "7k as max")
    assert v["pending_fields"] == ["size"], v["pending_fields"]
    assert "bangle size" in v["messages"][-1]["body"].lower()
    assert "two_tone" not in v["messages"][-1]["body"]

    v = say(client, v, f"no, can you make the {ordinal} option with 24K?")
    assert v["pending_fields"] == ["size"], v["pending_fields"]
    assert "bangle size" in v["messages"][-1]["body"].lower()
    assert "Good question" not in v["messages"][-1]["body"]
    assert "can't answer everything" not in v["messages"][-1]["body"]


def test_the_price_shown_to_the_customer_is_the_price_the_jeweller_gets_to_approve(client):
    v = say(client, begin(client), "Show me the stock options", stock_browse=True)
    chosen = options_message(v)["options"][1]
    say(client, say(client, v, chosen["name"]), "yes")  # the chosen piece is read back first
    queue = client.get("/api/jeweller/queue", headers=JW).json()["pending"]
    assert len(queue) == 1
    detail = client.get(f"/api/jeweller/quotes/{queue[0]['quote_id']}", headers=JW).json()
    assert detail["kind"] == "exact" and detail["chosen_sku"] == chosen["sku"]
    assert detail["quote"]["total_low"] == detail["quote"]["total_high"] == chosen["price"]


def test_options_are_shown_in_arabic_names_for_an_arabic_customer(client):
    v = begin(client, "خاتم ذهب وردي عيار 18 مقاس 12")
    v = say(client, v, "أرني خيارات المخزون", stock_browse=True)
    opts = options_message(v)["options"]
    assert all(any("؀" <= ch <= "ۿ" for ch in o["name"]) for o in opts)
    chips = [c["label"] for c in v["quick_replies"]]
    assert chips[:len(opts)] == [o["name"] for o in opts]
    assert chips[-1] == "لا شيء منها"
    assert "عرض خيارات أخرى" not in chips  # only the 18K rose gold pieces asked for: no further page


def test_only_the_case_owner_can_see_the_options(client):
    v = say(client, begin(client), "Show me the stock options", stock_browse=True)
    assert client.get(f"/api/cases/{v['case_id']}", headers={"X-Case-Token": "wrong"}).status_code == 404
    assert client.get(f"/api/cases/{v['case_id']}").status_code == 404


def test_the_custom_answer_never_shows_stock(client):
    v = say(client, begin(client), "A custom quote")
    assert not any(m["kind"] == "stock_options" for m in v["messages"]) and v["pending_fields"] == []


def test_a_conversation_without_the_choice_has_no_options_in_its_messages(client):
    v = say(client, begin(client), "actually size 13")  # not engaged
    assert all(m.get("options") is None for m in v["messages"])
