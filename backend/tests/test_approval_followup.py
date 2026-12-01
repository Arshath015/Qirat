import json
import re

from app.db.base import make_session_factory
from app.db.models import Inbox, NumberCheckLog, Outbox, QuoteRow
from app.llm.fake import FakeLLM
from tests.test_api import JW, answer, client, pending_quote, start  # noqa: F401


def _pending_quote(client, request="18K rose gold ring size 12 under AED 4,000"):
    case = start(client, request)
    for _ in range(5):
        if case["waiting"] != "customer":
            break
        fields = case["pending_fields"]
        response = "Yes, that is correct." if "confirm" in fields else "12"
        case = answer(client, case, response)
    assert case["waiting"] == "jeweller", case
    return case, pending_quote(client)


def _message_for(quote, budget="4,000"):
    return (
        f"The estimate is AED {quote['total_low']} to AED {quote['total_high']}, "
        f"while your budget is AED {budget}. Would you like to adjust the design or continue?"
    )


def _send_followup(client, qid, message):
    client.app.state.llm = FakeLLM([json.dumps({"text": message})])
    return client.post(
        f"/api/jeweller/quotes/{qid}/follow-up",
        headers=JW,
        json={"instruction": "Explain the current estimate and ask whether they want to change the design."},
    )


def test_followup_is_checked_and_pauses_approval_until_customer_confirms(client):
    case, qid = _pending_quote(client)
    detail = client.get(f"/api/jeweller/quotes/{qid}", headers=JW).json()
    result = _send_followup(client, qid, _message_for(detail["quote"]))

    assert result.status_code == 200, result.text
    assert result.json()["awaiting_customer_followup"] is True
    assert result.json()["conversation"][-1]["body"].startswith("The estimate is AED")
    thread = result.json()["followup_threads"][0]
    assert thread["instruction"] == "Explain the current estimate and ask whether they want to change the design."
    assert thread["messages"][-1]["direction"] == "out"
    assert thread["messages"][-1]["body"] == result.json()["conversation"][-1]["body"]
    customer_chat = client.get(
        f"/api/cases/{case['case_id']}", headers={"X-Case-Token": case["access_token"]},
    ).json()
    assert customer_chat["messages"][-1]["body"] == thread["messages"][-1]["body"]
    assert client.post(f"/api/jeweller/quotes/{qid}/approve", headers=JW).status_code == 409
    assert not any(m["kind"] == "quote" for m in client.get(
        f"/api/cases/{case['case_id']}", headers={"X-Case-Token": case["access_token"]}
    ).json()["messages"])

    answer(client, case, "Yes")
    detail = client.get(f"/api/jeweller/quotes/{qid}", headers=JW).json()
    assert detail["awaiting_customer_followup"] is False
    assert detail["status"] == "pending_approval"
    assert detail["conversation"][-1]["body"].startswith("Understood.")
    thread = detail["followup_threads"][0]
    assert thread["outcome"] == "customer_confirmed"
    assert [message["direction"] for message in thread["messages"]] == ["out", "in", "out"]
    assert client.post(f"/api/jeweller/quotes/{qid}/approve", headers=JW).json()["status"] == "sent"

    with make_session_factory(client.app.state.engine).begin() as session:
        checks = session.query(NumberCheckLog).filter_by(target_ref=qid).all()
        assert checks and checks[-1].ok


def test_number_check_blocks_a_followup_with_an_unverified_amount(client):
    _, qid = _pending_quote(client)
    response = _send_followup(client, qid, "Your estimate is AED 999999. Would you like to continue?")

    assert response.status_code == 409
    assert "number check" in response.json()["detail"].lower()
    detail = client.get(f"/api/jeweller/quotes/{qid}", headers=JW).json()
    assert detail["awaiting_customer_followup"] is False
    with make_session_factory(client.app.state.engine).begin() as session:
        assert session.query(Outbox).filter_by(quote_id=qid, kind="question").count() == 0
        check = session.query(NumberCheckLog).filter_by(target_ref=qid).one()
        assert not check.ok and check.mismatches_json


def test_number_check_accepts_customer_budget_recorded_in_spec(client):
    case, qid = _pending_quote(client)
    detail = client.get(f"/api/jeweller/quotes/{qid}", headers=JW).json()
    with make_session_factory(client.app.state.engine).begin() as session:
        for inbound in session.query(Inbox).filter_by(case_id=case["case_id"]):
            inbound.body = re.sub(r"\d[\d,]*(?:\.\d+)?", "", inbound.body)

    response = _send_followup(client, qid, _message_for(detail["quote"], "4,000"))

    assert response.status_code == 200, response.text
    thread = response.json()["followup_threads"][0]
    assert "AED 4,000" in thread["messages"][-1]["body"]


def test_followup_accepts_instructions_unrelated_to_budget(client):
    _, qid = _pending_quote(client)
    response = _send_followup(
        client, qid, "Would you prefer a diamond or sapphire for the centre stone?",
    )
    assert response.status_code == 200, response.text
    assert response.json()["conversation"][-1]["body"].startswith("Would you prefer")


def test_customer_change_supersedes_quote_and_returns_to_spec_conversation(client):
    case, qid = _pending_quote(client)
    detail = client.get(f"/api/jeweller/quotes/{qid}", headers=JW).json()
    assert _send_followup(client, qid, _message_for(detail["quote"])).status_code == 200

    reply = answer(client, case, "Could you make the centre stone smaller?")
    old = client.get(f"/api/jeweller/quotes/{qid}", headers=JW).json()
    assert old["status"] == "superseded"
    assert old["awaiting_customer_followup"] is False
    assert old["followup_threads"][0]["outcome"] == "customer_requested_change"
    assert reply["waiting"] in {"customer", "jeweller"}
    assert not reply["finished"]


def test_customer_decline_closes_followup_without_sending_quote(client):
    case, qid = _pending_quote(client)
    detail = client.get(f"/api/jeweller/quotes/{qid}", headers=JW).json()
    assert _send_followup(client, qid, _message_for(detail["quote"])).status_code == 200

    reply = answer(client, case, "No thanks, I don't want to go ahead.")
    assert reply["finished"] is True
    assert reply["quote_status"] == "customer_declined"
    detail = client.get(f"/api/jeweller/quotes/{qid}", headers=JW).json()
    assert detail["status"] == "customer_declined"
    assert detail["followup_threads"][0]["outcome"] == "customer_declined"
    assert client.get("/api/jeweller/history?status=customer_declined", headers=JW).json()["counts"]["customer_declined"] == 1
    with make_session_factory(client.app.state.engine).begin() as session:
        assert session.query(Outbox).filter_by(quote_id=qid, kind="quote").count() == 0


def test_jeweller_can_reject_while_followup_is_waiting(client):
    _, qid = _pending_quote(client)
    detail = client.get(f"/api/jeweller/quotes/{qid}", headers=JW).json()
    assert _send_followup(client, qid, _message_for(detail["quote"])).status_code == 200

    response = client.post(
        f"/api/jeweller/quotes/{qid}/reject", headers=JW, json={"reason": "Not proceeding."},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "rejected"
    assert response.json()["awaiting_customer_followup"] is False
    assert response.json()["followup_threads"][0]["outcome"] == "jeweller_rejected"


def test_customer_question_gets_an_agent_reply_without_releasing_approval(client):
    case, qid = _pending_quote(client)
    detail = client.get(f"/api/jeweller/quotes/{qid}", headers=JW).json()
    answer_text = f"The current estimate is AED {detail['quote']['total_low']} to AED {detail['quote']['total_high']}."
    client.app.state.llm = FakeLLM([
        json.dumps({"text": _message_for(detail["quote"])}),
        json.dumps({"text": answer_text}),
    ])
    sent = client.post(
        f"/api/jeweller/quotes/{qid}/follow-up", headers=JW,
        json={"instruction": "Ask whether they would like to continue or change the design."},
    )
    assert sent.status_code == 200

    reply = answer(client, case, "What is the current estimate?")
    updated = client.get(f"/api/jeweller/quotes/{qid}", headers=JW).json()
    assert reply["waiting"] == "customer"
    assert updated["awaiting_customer_followup"] is True
    assert updated["conversation"][-1]["body"] == answer_text
    thread = updated["followup_threads"][0]
    assert [message["direction"] for message in thread["messages"]] == ["out", "in", "out"]
    assert thread["messages"][-1]["body"] == answer_text
