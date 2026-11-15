"""F2-4: Case 2's 'hmm 18k probably?' was priced with only a quiet chip. Now the hedge survives later turns, and the jeweller
must acknowledge that specific flag before the quote can be approved."""
import json

import pytest

from app.approval.service import ApprovalError, ack_required, approve
from app.db.models import QuoteRow
from app.llm.fake import FakeLLM
from app.planner.loop import customer_reply, resume, start_case
from app.spec.extract import extract
from app.config import Settings
from tests.test_api import JW, client, start  # noqa: F401  (client is a fixture)

S = Settings()
FIRST = "hmm 18k probably? like this ring but ok"


def reread_llm():
    """The model re-reads karat 18 from our 'already known' context on every turn (the live cause of the lost hedge)."""
    return FakeLLM(lambda s, u: json.dumps({"text": json.loads(u)["draft"]}) if '"draft"' in u
                   else json.dumps({"piece_type": "ring", "metal": "gold", "karat": 18, "colour": "rose"}))


def test_the_hedge_survives_a_later_turn_where_the_model_re_reads_the_value():
    first = extract(FIRST, llm=None, settings=S)
    assert first.spec.karat.hedged and first.spec.karat.confidence <= 0.5
    later = extract("size 7 please", llm=reread_llm(), settings=S, existing=first.spec, asked=["size"]).spec
    assert later.karat.value == 18 and later.karat.hedged and later.karat.confidence <= 0.5  # was: 0.65, hedged False


def test_a_clear_restatement_by_the_customer_still_confirms_it():
    first = extract(FIRST, llm=None, settings=S)
    later = extract("yes, 18K", llm=None, settings=S, existing=first.spec, answering_field="karat").spec
    assert later.karat.confidence == 1.0 and not later.karat.hedged


def test_a_quote_with_an_unconfirmed_karat_cannot_be_approved_without_naming_the_flag(ctx, db):
    ctx.llm = reread_llm()
    st = start_case(ctx, FIRST + " size 7")
    for reply in ("not sure", "dunno", "no budget", "ok"):
        if st.quote_id:
            break
        st = customer_reply(ctx, st.case_id, reply)
    assert st.quote_id, (st.pending_fields, st.escalation)
    row = db.get(QuoteRow, st.quote_id)
    needed = ack_required(row.flags_json)
    assert needed, row.flags_json
    with pytest.raises(ApprovalError, match="Acknowledge"):
        approve(ctx.session, st.quote_id, "j", ctx.now())
    with pytest.raises(ApprovalError, match="Acknowledge"):
        approve(ctx.session, st.quote_id, "j", ctx.now(), acknowledged=["photo:low_quality"])  # a different flag does not count
    approve(ctx.session, st.quote_id, "j", ctx.now(), acknowledged=needed)
    assert db.get(QuoteRow, st.quote_id).status == "approved"
    assert all(f"acknowledged:{f}" in db.get(QuoteRow, st.quote_id).flags_json for f in needed)  # recorded on the quote


def test_the_api_refuses_with_409_and_the_detail_lists_what_to_acknowledge(client):
    case = start(client, "hmm 18k probably? rose gold ring size 7")
    hdr = {"X-Case-Token": case["access_token"]}
    for reply in ("not sure", "dunno", "no budget"):
        client.post(f"/api/cases/{case['case_id']}/reply", data={"text": reply}, headers=hdr)
    pending = client.get("/api/jeweller/queue", headers=JW).json()["pending"]
    assert pending
    qid = pending[0]["quote_id"]
    detail = client.get(f"/api/jeweller/quotes/{qid}", headers=JW).json()
    assert detail["ack_required"]
    r = client.post(f"/api/jeweller/quotes/{qid}/approve", headers=JW)
    assert r.status_code == 409 and "Acknowledge" in r.json()["detail"]
    r = client.post(f"/api/jeweller/quotes/{qid}/approve", headers=JW, json={"acknowledged": detail["ack_required"]})
    assert r.status_code == 200
