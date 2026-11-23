"""'Give me both 9K and 18K': the same piece is quoted in each karat, side by side, decided together by the jeweller, and the customer
receives both to choose from (before this the case stalled with no quote and was handed to the jeweller)."""
from app.spec import rules
from tests.test_stock_choice_api import begin, client, say  # noqa: F401  (client is a fixture)

JW = {"Authorization": "Bearer test-token", "X-Jeweller-Name": "Salim"}
PIECE = "a rose gold ring, size 6, with a 1 carat diamond"


def outs(v):
    return [m["body"] for m in v["messages"] if m["direction"] == "out"]


def queue(client):
    return client.get("/api/jeweller/queue", headers=JW).json()


def test_reading_two_karats_asked_for_together():
    assert rules.extract_karat_pair(rules.prepare("in 9K and 18K please")) == [9, 18]
    assert rules.extract_karat_pair(rules.prepare("18K or 21K")) == []  # an "or" is a candidate pair, not a request for both
    assert rules.wants_both("give both the option") and rules.wants_both("either is fine") and not rules.wants_both("the first one")
    assert rules.extract_karat(rules.prepare("9K and 18K")) is None  # no single karat is picked


def test_asking_for_two_karats_in_the_first_message_gives_two_quotes_in_one_decision(client):
    v = begin(client, f"{PIECE}, in 9K and 18K")
    if v["pending_fields"] == ["stock_choice"]:
        v = say(client, v, "Custom quote")
    assert v["waiting"] == "jeweller" and not v["needs_person"], (v["pending_fields"], outs(v)[-2:])
    q = queue(client)["pending"]
    assert len(q) == 1 and q[0]["bundle"]["kind"] == "karats" and q[0]["bundle"]["stock_name"] in ("9K", "18K")
    detail = client.get(f"/api/jeweller/quotes/{q[0]['quote_id']}", headers=JW).json()
    b = detail["bundle"]
    assert b["kind"] == "karats" and [o["label"] for o in b["options"]] == ["9K", "18K"]
    low, high = (float(o["total_low"]) for o in b["options"])
    assert low < high  # 9K is cheaper than 18K for the same piece
    assert all("sku" not in o for o in b["options"])  # no stock piece in a karat comparison


def test_the_chat_that_stalled_now_quotes_both(client):
    v = begin(client, f"is there anything similar to this {PIECE}?")
    v = say(client, v, "maybe 9 or even 18 is fine")
    assert "9K or 18K" in outs(v)[-1]
    v = say(client, v, "give both the option, let me check the price and then proceed")
    for _ in range(4):  # the assistant may confirm the stone or ask stock-or-custom first; the karat question is NOT asked again
        if v["waiting"] == "jeweller":
            break
        assert "karat" not in v["pending_fields"], outs(v)[-2:]
        v = say(client, v, "Custom quote" if v["pending_fields"] == ["stock_choice"] else "yes")
    assert v["waiting"] == "jeweller" and not v["needs_person"], (v["pending_fields"], outs(v)[-2:])
    assert len(queue(client)["pending"]) == 1 and not queue(client)["needs_attention"]


def test_approving_both_sends_two_quotes_labelled_by_karat_and_the_customer_accepts_one(client):
    v = begin(client, f"{PIECE}, in 9K and 18K")
    if v["pending_fields"] == ["stock_choice"]:
        v = say(client, v, "Custom quote")
    q = queue(client)["pending"][0]
    r = client.post(f"/api/jeweller/bundles/{q['bundle']['id']}/decide", headers=JW,
                    json={"approve": ["custom", "stock"], "acknowledged": ["side_stones:count_unknown", "unconfirmed:karat"]})
    if r.status_code != 200:  # price-driving details the customer never confirmed must be acknowledged by name
        need = [w.strip() for w in r.json()["detail"].split(":", 1)[1].split(".")[0].split(",")]
        r = client.post(f"/api/jeweller/bundles/{q['bundle']['id']}/decide", headers=JW, json={"approve": ["custom", "stock"], "acknowledged": need})
    assert r.status_code == 200, r.text
    view = client.get(f"/api/cases/{v['case_id']}", headers={"X-Case-Token": v["access_token"]}).json()
    cards = [m["quote"] for m in view["messages"] if m["quote"]]
    assert [c["option_label"] for c in cards] == ["9K", "18K"] and all(c["status"] == "sent" for c in cards)
    assert any("same piece in two different karats" in b for b in outs(view))
    acc = client.post(f"/api/cases/{v['case_id']}/accept", params={"quote_id": cards[1]["ref"]}, headers={"X-Case-Token": v["access_token"]})
    assert acc.status_code == 200, acc.text


def test_a_single_karat_is_unaffected(client):
    v = begin(client, f"{PIECE}, 18K")
    if v["pending_fields"] == ["stock_choice"]:
        v = say(client, v, "Custom quote")
    q = queue(client)["pending"]
    assert len(q) == 1 and q[0]["bundle"] is None
