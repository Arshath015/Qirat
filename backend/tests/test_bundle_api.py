"""The approval side of a custom + stock bundle: one decision for one case, approve one, both or neither."""
import pytest

from app.db.base import make_session_factory
from app.db.models import JobTicket, Outbox, QuoteRow
from tests.test_api import JW
from tests.test_stock_choice_api import begin, client, options_message, say  # noqa: F401  (client is a fixture)


def make_bundle(client):
    v = say(client, begin(client), "Both")
    v = say(client, v, "Show me the stock options") if v["pending_fields"] == ["stock_choice"] else v
    chosen = options_message(v)["options"][0]
    v = say(client, v, chosen["name"])
    queue = client.get("/api/jeweller/queue", headers=JW).json()["pending"]
    assert len(queue) == 1 and queue[0]["bundle"], queue  # ONE entry for the pair
    return v, queue[0], chosen


def detail(client, qid):
    return client.get(f"/api/jeweller/quotes/{qid}", headers=JW).json()


def decide(client, bundle_id, **body):
    return client.post(f"/api/jeweller/bundles/{bundle_id}/decide", headers=JW, json=body)


def customer_cards(client, v):
    r = client.get(f"/api/cases/{v['case_id']}", headers={"X-Case-Token": v["access_token"]}).json()
    return r, [m["quote"] for m in r["messages"] if m["quote"]]


def test_the_pair_is_one_queue_entry_and_both_quotes_show_both_options_side_by_side(client):
    v, entry, chosen = make_bundle(client)
    b = entry["bundle"]
    assert b["stock_sku"] == chosen["sku"] and b["stock_name"] and b["stock_total"] == chosen["price"]
    custom, stock = detail(client, entry["quote_id"]), detail(client, b["stock_quote_id"])
    for d, this in ((custom, "custom"), (stock, "stock")):  # whichever of the two the jeweller opens, the whole pair is there
        assert d["bundle"]["id"] == b["id"] and d["bundle"]["this"] == this and d["bundle"]["status"] == "pending"
        opts = {o["option"]: o for o in d["bundle"]["options"]}
        assert opts["custom"]["kind"] == "range" and opts["stock"]["kind"] == "exact"
        assert opts["stock"]["total_low"] == chosen["price"] and opts["stock"]["name_en"] and opts["stock"]["sku"] == chosen["sku"]
        assert client.get(opts["stock"]["image_url"]).status_code == 200  # the stock photo
        assert opts["custom"]["status"] == opts["stock"]["status"] == "pending_approval"


def test_a_bundled_quote_cannot_be_approved_rejected_or_edited_on_its_own_through_the_api(client):
    _, entry, _ = make_bundle(client)
    for qid in (entry["quote_id"], entry["bundle"]["stock_quote_id"]):
        assert client.post(f"/api/jeweller/quotes/{qid}/approve", headers=JW).status_code == 409
        assert client.post(f"/api/jeweller/quotes/{qid}/reject", headers=JW, json={"reason": "x"}).status_code == 409
        assert client.post(f"/api/jeweller/quotes/{qid}/edit", headers=JW, json={"karat": 22}).status_code == 409
        assert detail(client, qid)["status"] == "pending_approval"


def test_approving_both_sends_both_and_the_customer_picks_one(client):
    v, entry, chosen = make_bundle(client)
    r = decide(client, entry["bundle"]["id"], approve=["custom", "stock"])
    assert r.status_code == 200, r.text
    view, cards = customer_cards(client, v)
    assert sorted(c["option"] for c in cards) == ["custom", "stock"] and all(c["status"] == "sent" for c in cards)
    stock_card = next(c for c in cards if c["option"] == "stock")
    assert stock_card["piece"] == chosen["name"] and stock_card["total_low"] == chosen["price"]
    hdr = {"X-Case-Token": v["access_token"]}
    assert client.post(f"/api/cases/{v['case_id']}/accept", headers=hdr).status_code == 409  # which one?
    assert client.post(f"/api/cases/{v['case_id']}/accept?quote_id=Q-2099-0001", headers=hdr).status_code == 409
    ok = client.post(f"/api/cases/{v['case_id']}/accept?quote_id={stock_card['ref']}", headers=hdr)
    assert ok.status_code == 200
    _, cards = customer_cards(client, v)
    assert {c["option"]: c["status"] for c in cards} == {"custom": "superseded", "stock": "accepted"}
    with make_session_factory(client.app.state.engine).begin() as s:
        assert s.query(JobTicket).one().quote_id == stock_card["ref"]  # the job opens for the option they chose


@pytest.mark.parametrize("which", ["custom", "stock"])
def test_approving_one_sends_only_that_one(client, which):
    v, entry, _ = make_bundle(client)
    assert decide(client, entry["bundle"]["id"], approve=[which]).status_code == 200
    _, cards = customer_cards(client, v)
    assert [c["option"] for c in cards] == [which]  # the other was never shown to the customer
    ok = client.post(f"/api/cases/{v['case_id']}/accept", headers={"X-Case-Token": v["access_token"]})
    assert ok.status_code == 200  # nothing to disambiguate
    with make_session_factory(client.app.state.engine).begin() as s:
        statuses = sorted(q.status for q in s.query(QuoteRow))
    assert statuses == ["accepted", "rejected"]


def test_approving_neither_closes_the_case_and_sends_nothing(client):
    v, entry, _ = make_bundle(client)
    assert decide(client, entry["bundle"]["id"], approve=[], reject_reason="not viable").status_code == 200
    _, cards = customer_cards(client, v)
    assert cards == []
    with make_session_factory(client.app.state.engine).begin() as s:
        assert sorted(q.status for q in s.query(QuoteRow)) == ["rejected", "rejected"]
        assert s.query(Outbox).filter_by(kind="quote").count() == 0
    assert client.get("/api/jeweller/queue", headers=JW).json()["pending"] == []


def test_the_acknowledgement_gate_holds_for_a_bundle_in_the_api(client):
    v, entry, _ = make_bundle(client)
    with make_session_factory(client.app.state.engine).begin() as s:
        q = s.get(QuoteRow, entry["bundle"]["stock_quote_id"])
        q.flags_json = [*q.flags_json, "unconfirmed:karat"]
    stock = detail(client, entry["bundle"]["stock_quote_id"])
    assert stock["bundle"]["options"][1]["ack_required"] == ["unconfirmed:karat"]
    r = decide(client, entry["bundle"]["id"], approve=["custom", "stock"])
    assert r.status_code == 409 and "unconfirmed:karat" in r.json()["detail"]
    assert detail(client, entry["quote_id"])["status"] == "pending_approval"  # nothing was approved, not even the custom one
    assert decide(client, entry["bundle"]["id"], approve=["custom", "stock"], acknowledged=["unconfirmed:karat"]).status_code == 200


def test_a_bundle_is_decided_once_and_bad_requests_are_refused(client):
    _, entry, _ = make_bundle(client)
    bid = entry["bundle"]["id"]
    assert decide(client, bid, approve=["both"]).status_code == 409  # not an option
    assert decide(client, "B-2099-0001", approve=["custom"]).status_code == 404
    assert client.post(f"/api/jeweller/bundles/{bid}/decide", json={"approve": ["custom"]}).status_code in (401, 403)  # needs the jeweller token
    assert decide(client, bid, approve=["custom"]).status_code == 200
    assert decide(client, bid, approve=["stock"]).status_code == 409  # already decided


def test_history_tags_which_option_each_quote_was(client):
    v, entry, _ = make_bundle(client)
    decide(client, entry["bundle"]["id"], approve=["custom", "stock"])
    items = client.get("/api/jeweller/history", headers=JW).json()["items"]
    assert sorted(i["option"] for i in items) == ["custom", "stock"]


def test_the_decision_answers_with_the_quote_the_jeweller_is_looking_at(client):
    """The old response was always the custom quote: approving from the stock quote's page swapped the page to a different quote."""
    _, entry, _ = make_bundle(client)
    stock_id = entry["bundle"]["stock_quote_id"]
    r = decide(client, entry["bundle"]["id"], approve=["custom", "stock"], quote_id=stock_id)
    assert r.status_code == 200 and r.json()["quote_id"] == stock_id and r.json()["status"] == "sent"


def test_the_decision_answers_with_the_custom_quote_by_default_and_ignores_a_foreign_quote_id(client):
    _, entry, _ = make_bundle(client)
    r = decide(client, entry["bundle"]["id"], approve=["stock"], quote_id="Q-2099-0001")
    assert r.status_code == 200 and r.json()["quote_id"] == entry["quote_id"]
