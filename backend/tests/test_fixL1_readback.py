"""Before a custom quote is prepared the assistant reads the details back (and asks whether the budget is fixed), instead of going
straight to 'your quote is being checked'."""
from datetime import datetime

from app.messages.greetings import strip_greeting
import pytest
from fastapi.testclient import TestClient

from app.api.main import create_app
from app.config import Settings
from app.db.base import make_session_factory
from app.planner import confirm
from app.seed import seed

NOW = datetime(2026, 11, 15, 12, 0)
JW = {"Authorization": "Bearer test-token"}
REQUEST = "a pink sapphire ring, 24K, rose gold, 4 carat sapphire, size 7, budget AED 8000"


@pytest.fixture
def client(tmp_path):
    settings = Settings(database_url=f"sqlite:///{tmp_path / 'api.db'}", media_dir=str(tmp_path / "media"), jeweller_token="test-token",
                        llm_provider="fake", stock_choice_enabled=False, confirm_before_quote_enabled=True)
    app = create_app(settings, clock=lambda: NOW)
    with make_session_factory(app.state.engine).begin() as s:
        seed(s, NOW)
    with TestClient(app) as c:
        c.app = app
        yield c


def begin(client, text=REQUEST):
    r = client.post("/api/cases", data={"text": text})
    assert r.status_code == 200, r.text
    return r.json()


def say(client, case, text):
    r = client.post(f"/api/cases/{case['case_id']}/reply", data={"text": text}, headers={"X-Case-Token": case["access_token"]})
    assert r.status_code == 200, r.text
    return {**r.json(), "access_token": case["access_token"]}


def outs(v):
    return [m["body"] for m in v["messages"] if m["direction"] == "out"]


def pending(client):
    return client.get("/api/jeweller/queue", headers=JW).json()["pending"]


def test_reading_the_replies():
    for text, want in (("yes", "yes"), ("Yes, that's right", "yes"), ("yes, and my budget is flexible", "flexible"), ("there is some room", "flexible"),
                       ("yes but it is fixed", "fixed"), ("not more than that", "fixed"), ("no", "change"), ("I want to change something", "change"),
                       ("no, make it 22K please, and a bigger stone", None), ("نعم", "yes"), ("نعم، وميزانيتي مرنة", "flexible")):
        assert confirm.read_reply(text) == want, text


def test_the_details_are_read_back_with_the_budget_before_anything_is_quoted(client):
    v = begin(client)
    last = strip_greeting(outs(v)[-1])
    assert last.startswith("Before I prepare your quote") and "24K" in last and "rose gold ring" in last and "4 carat" in last and "8,000" in last, last
    assert "size 7" in last and "fixed or is there some room" in last
    assert v["pending_fields"] == ["confirm"] and v["waiting"] == "customer"
    assert pending(client) == []  # nothing was priced yet
    assert [c["label"] for c in v["quick_replies"]] == ["Yes, that's right", "Budget is flexible", "Budget is fixed", "Change something"]


def test_per_piece_budget_scope_is_read_back_and_kept_for_the_jeweller(client):
    v = begin(client, REQUEST + " each")
    assert "8,000 per piece" in strip_greeting(outs(v)[-1])
    v = say(client, v, "Yes, and my budget is flexible")
    quote_id = pending(client)[0]["quote_id"]
    detail = client.get(f"/api/jeweller/quotes/{quote_id}", headers=JW).json()
    budget = next(row for row in detail["spec_rows"] if row["field"] == "budget_aed")
    assert budget["value"] == "8000 per piece"
    assert detail["spec"]["budget_scope"] == "per_piece"


def test_yes_and_flexible_prepares_the_quote_and_tells_the_jeweller_the_budget_can_move(client):
    v = say(client, begin(client), "Yes, and my budget is flexible")
    assert v["waiting"] == "jeweller", (v["pending_fields"], outs(v)[-2:])
    q = pending(client)
    assert len(q) == 1
    d = client.get(f"/api/jeweller/quotes/{q[0]['quote_id']}", headers=JW).json()
    assert d["fit"]["budget"]["flex"] == "flexible"
    assert d["fit"]["budget"]["status"] in ("over", "may_exceed")  # a 4 carat sapphire in 24K is above AED 8,000: the jeweller sees it


def test_fixed_is_passed_on_too(client):
    say(client, begin(client), "yes but my budget is fixed")
    d = client.get(f"/api/jeweller/quotes/{pending(client)[0]['quote_id']}", headers=JW).json()
    assert d["fit"]["budget"]["flex"] == "fixed"


def test_change_something_asks_what_and_reads_it_back_again_with_the_change(client):
    v = say(client, begin(client), "Change something")
    assert outs(v)[-1] == "Of course. What would you like to change?" and pending(client) == []
    v = say(client, v, "make it 22K")
    last = outs(v)[-1]
    assert last.startswith("Before I prepare your quote") and "22K" in last and "24K" not in last, last
    v = say(client, v, "yes")
    assert v["waiting"] == "jeweller" and len(pending(client)) == 1


def test_a_correction_in_the_reply_is_applied_and_read_back_again(client):
    v = say(client, begin(client), "no, make it 22K please")
    last = outs(v)[-1]
    assert last.startswith("Before I prepare your quote") and "22K" in last, last
    assert pending(client) == []


def test_a_customer_who_keeps_changing_things_is_not_blocked_after_three_read_backs(client):
    v = begin(client)
    for karat in ("22K", "21K"):
        v = say(client, v, f"no, make it {karat}")
    v = say(client, v, "no, make it 18K")
    assert v["waiting"] == "jeweller", (v["pending_fields"], outs(v)[-1])
    assert len(pending(client)) == 1


def test_the_arabic_read_back(client):
    v = begin(client, "خاتم ذهب وردي عيار 24 بياقوت 4 قيراط مقاس 7")
    assert v["pending_fields"] == ["confirm"] or "قبل أن أجهّز" in " ".join(outs(v))
