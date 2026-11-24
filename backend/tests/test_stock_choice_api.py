"""The stock options reach the CUSTOMER: real catalog photo and exact price for each piece, through the customer API."""
from datetime import datetime

from app.messages.greetings import strip_greeting
import pytest
from fastapi.testclient import TestClient

from app.api.main import create_app
from app.config import Settings
from app.db.base import make_session_factory
from app.seed import seed
from tests.test_api import JW

NOW = datetime(2026, 11, 15, 12, 0)
REQUEST = "18K rose gold ring size 12"


@pytest.fixture
def client(tmp_path):
    settings = Settings(database_url=f"sqlite:///{tmp_path / 'api.db'}", media_dir=str(tmp_path / "media"), jeweller_token="test-token",
                        llm_provider="fake", stock_choice_enabled=True)
    app = create_app(settings, clock=lambda: NOW)
    with make_session_factory(app.state.engine).begin() as s:
        seed(s, NOW)
    with TestClient(app) as c:
        c.app = app
        yield c


def begin(client, text=REQUEST, **extra):
    r = client.post("/api/cases", data={"text": text, **extra})
    assert r.status_code == 200, r.text
    return r.json()


def say(client, case, text):
    r = client.post(f"/api/cases/{case['case_id']}/reply", data={"text": text}, headers={"X-Case-Token": case["access_token"]})
    assert r.status_code == 200, r.text
    return {**r.json(), "access_token": case["access_token"]}


def options_message(view):
    return next(m for m in view["messages"] if m["kind"] == "stock_options")


def test_the_customer_is_asked_with_three_chips_through_the_api(client):
    v = begin(client)
    assert v["pending_fields"] == ["stock_choice"] and v["waiting"] == "customer"
    assert [c["label"] for c in v["quick_replies"]] == ["Stock options", "Custom quote", "Both"]
    assert strip_greeting(v["messages"][-1]["body"]).startswith("We have some similar pieces in stock")


def test_asking_for_stock_options_shows_each_piece_with_its_photo_and_exact_price(client):
    v = say(client, begin(client), "Show me the stock options")
    opts = options_message(v)["options"]
    assert 1 <= len(opts) <= 3 and v["pending_fields"] == ["stock_pick"]
    for o in opts:
        assert o["name"] and o["currency"] == "AED" and o["price"] and o["sku"].startswith("SKU-")
        r = client.get(o["image_url"])  # the photo loads with no token: it is catalog data, not a customer upload
        assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and r.content[:3] == b"\xff\xd8\xff"
    chips = [c["label"] for c in v["quick_replies"]]
    assert chips[:-1] == [o["name"] for o in opts] and chips[-1] == "None of these"


def test_the_price_shown_to_the_customer_is_the_price_the_jeweller_gets_to_approve(client):
    v = say(client, begin(client), "Show me the stock options")
    chosen = options_message(v)["options"][1]
    say(client, say(client, v, chosen["name"]), "yes")  # the chosen piece is read back first
    queue = client.get("/api/jeweller/queue", headers=JW).json()["pending"]
    assert len(queue) == 1
    detail = client.get(f"/api/jeweller/quotes/{queue[0]['quote_id']}", headers=JW).json()
    assert detail["kind"] == "exact" and detail["chosen_sku"] == chosen["sku"]
    assert detail["quote"]["total_low"] == detail["quote"]["total_high"] == chosen["price"]


def test_options_are_shown_in_arabic_names_for_an_arabic_customer(client):
    v = begin(client, "خاتم ذهب وردي عيار 18 مقاس 12")
    v = say(client, v, "أرني خيارات المخزون")
    opts = options_message(v)["options"]
    assert all(any("؀" <= ch <= "ۿ" for ch in o["name"]) for o in opts)
    assert [c["label"] for c in v["quick_replies"]][:-1] == [o["name"] for o in opts]


def test_only_the_case_owner_can_see_the_options(client):
    v = say(client, begin(client), "Show me the stock options")
    assert client.get(f"/api/cases/{v['case_id']}", headers={"X-Case-Token": "wrong"}).status_code == 404
    assert client.get(f"/api/cases/{v['case_id']}").status_code == 404


def test_the_custom_answer_never_shows_stock(client):
    v = say(client, begin(client), "A custom quote")
    assert not any(m["kind"] == "stock_options" for m in v["messages"]) and v["pending_fields"] == []


def test_a_conversation_without_the_choice_has_no_options_in_its_messages(client):
    v = say(client, begin(client), "actually size 13")  # not engaged
    assert all(m.get("options") is None for m in v["messages"])
