import json
import re
from decimal import Decimal as D

import pytest

from app.approval.service import approve, reject
from app.db.models import AuditLog, Case, JobTicket, NumberCheckLog, Outbox, QuoteRow, RateWatch
from app.llm.fake import FakeLLM
from app.numcheck.check import check_quote_text
from app.planner import policy
from app.planner.loop import advance, customer_reply, detect_language, load_state, resume, start_case
from app.planner.state import CaseState
from app.pricing.types import Quote
from app.spec.schema import Spec

DEMO = "Like this ring, in 18K rose gold with a 0.5 carat diamond, under AED 6,000"


def tools_run(db, case_id):
    return [r.tool for r in db.query(AuditLog).filter_by(case_id=case_id).order_by(AuditLog.step_no)]


def test_demo_flow_photo_to_workshop_order(ctx, db):
    # 1. request -> the agent asks exactly one question (ring size) and waits for the customer
    st = start_case(ctx, DEMO)
    assert st.waiting == "customer" and st.pending_fields == ["size"]
    questions = db.query(Outbox).filter_by(kind="question").all()
    assert len(questions) == 1 and "ring size" in questions[0].body

    # 2. customer answers -> rate, match, price, preview, approval request, then waits for the jeweller
    st = customer_reply(ctx, st.case_id, "14")
    assert st.waiting == "jeweller" and st.quote_status == "pending_approval"
    assert tools_run(db, st.case_id) == [
        "extract_spec", "ask_customer", "wait_customer", "extract_spec", "get_gold_rate", "match_inventory",
        "price_quote", "render_preview", "request_approval", "wait_jeweller"]
    assert db.query(Outbox).filter_by(kind="quote").count() == 0  # nothing reaches the customer yet
    assert st.top_reliable and st.top_sku == "SKU-001"  # exact stock price is quoted

    # 3. jeweller approves -> quote sent, job ticket, rate watch, done
    approve(ctx.session, st.quote_id, "jeweller", ctx.now())
    st = resume(ctx, st.case_id)
    assert st.finished and st.outcome == "completed"
    assert tools_run(db, st.case_id)[-4:] == ["wait_jeweller", "send_quote", "watch_rate", "finish"]  # no order until the customer accepts
    quote_msg = db.query(Outbox).filter_by(kind="quote").one()
    quote = Quote.model_validate(db.get(QuoteRow, st.quote_id).quote_json)
    assert "6,130.69" in quote_msg.body and check_quote_text(quote_msg.body, quote).ok
    assert db.query(JobTicket).count() == 0 and db.query(RateWatch).count() == 1
    assert db.get(Case, st.case_id).status == "done"

    # 4. the customer accepts -> the workshop job opens and the order is confirmed to them
    from app.watcher.reprice import accept_quote
    accept_quote(ctx, st.case_id)
    st = resume(ctx, st.case_id)
    assert st.finished and tools_run(db, st.case_id)[-2:] == ["create_job_ticket", "finish"]
    assert db.query(JobTicket).count() == 1


def test_every_step_is_audited_with_input_output_confidence(ctx, db):
    st = start_case(ctx, DEMO)
    st = customer_reply(ctx, st.case_id, "14")
    rows = db.query(AuditLog).filter_by(case_id=st.case_id).order_by(AuditLog.step_no).all()
    assert [r.step_no for r in rows] == list(range(1, len(rows) + 1))
    by = {r.tool: r for r in reversed(rows)}  # first occurrence of each tool
    assert by["extract_spec"].confidence is not None and by["extract_spec"].input_json["text"] == DEMO
    assert by["price_quote"].output_json["quote"]["total_low"]
    assert by["match_inventory"].confidence is not None
    assert all(r.decided_by == "policy" and r.latency_ms is not None for r in rows)


def test_arabic_case_uses_arabic_messages(ctx, db):
    st = start_case(ctx, "أريد خاتم ذهب عيار ١٨ لون وردي، ميزانيتي ٦٠٠٠ درهم")
    assert st.language == "ar" and st.pending_fields == ["size"]
    assert "مقاس" in db.query(Outbox).filter_by(kind="question").one().body
    st = customer_reply(ctx, st.case_id, "١٤")
    assert st.waiting == "jeweller"
    approve(ctx.session, st.quote_id, "j", ctx.now())
    resume(ctx, st.case_id)
    assert "درهم" in db.query(Outbox).filter_by(kind="quote").one().body


def test_custom_request_gets_a_range_when_no_reliable_stock_match(ctx, db):
    st = start_case(ctx, "22K yellow gold bracelet 18 cm")
    assert st.waiting == "jeweller" and not st.top_reliable
    q = db.get(QuoteRow, st.quote_id)
    assert q.kind == "range"


def test_unanswered_required_field_escalates_after_two_asks(ctx, db):
    st = start_case(ctx, "I want a gold ring")  # karat, size, colour missing
    assert st.waiting == "customer"
    for _ in range(6):
        st = customer_reply(ctx, st.case_id, "hmm not sure")
        if st.waiting != "customer":
            break
    assert st.waiting == "jeweller" and st.escalation.startswith("customer_did_not_answer")
    assert db.get(Case, st.case_id).status == "needs_attention"


def test_stale_rate_escalates_instead_of_guessing(ctx, db):
    from datetime import datetime
    ctx.now = lambda: datetime(2026, 12, 30, 9, 0)
    st = start_case(ctx, "18K rose gold ring size 12")
    assert st.waiting == "jeweller" and "rate" in (st.price_failure or "")
    assert st.quote_id is None
    # jeweller enters today's rate, case resumes and gets priced
    from app.pricing.repo import append_gold_rate
    append_gold_rate(db, 18, D("230.00"), effective_at=datetime(2026, 12, 30, 8, 0))
    st = resume(ctx, st.case_id)
    assert st.quote_status == "pending_approval"


def test_rejected_quote_ends_the_case_and_sends_nothing(ctx, db):
    st = start_case(ctx, "18K rose gold ring size 12")
    reject(ctx.session, st.quote_id, "j", "too cheap", ctx.now())
    st = resume(ctx, st.case_id)
    assert st.finished and st.outcome == "rejected"
    assert db.query(Outbox).filter_by(kind="quote").count() == 0
    assert db.get(Case, st.case_id).status == "rejected"


def test_preview_failure_never_blocks_the_quote(ctx, db):
    ctx.settings = ctx.settings.model_copy(update={"preview_provider": "none"})
    st = start_case(ctx, "18K rose gold ring size 12")
    assert st.waiting == "jeweller" and st.quote_status == "pending_approval"
    assert "preview:skipped" in db.get(QuoteRow, st.quote_id).flags_json


# ------------------------------------------------------------------ the LLM planner
def llm_ctx(ctx, replies):
    """A planner LLM. Extraction and wording prompts (no legal_next_moves) get an empty JSON object, so only the
    planner behaviour is under test here."""
    ctx.settings = ctx.settings.model_copy(update={"planner_use_llm": True})
    if callable(replies):
        fn = replies
        replies = lambda system, user: fn(system, user) if "legal_next_moves" in user else "{}"  # noqa: E731
    ctx.llm = FakeLLM(replies)
    return ctx


def test_llm_chooses_among_legal_moves_and_is_audited(ctx, db):
    # After the spec is complete both get_gold_rate and match_inventory are legal: the LLM picks the matcher first.
    llm_ctx(ctx, lambda system, user: json.dumps(
        {"tool": "match_inventory" if "match_inventory" in user and '"stock_matched": false' in user else
         json.loads(user)["legal_next_moves"][0], "reason": "matching first"}))
    st = start_case(ctx, "18K rose gold ring size 12")
    names = tools_run(db, st.case_id)
    assert names.index("match_inventory") < names.index("get_gold_rate")
    llm_rows = db.query(AuditLog).filter_by(case_id=st.case_id, decided_by="llm").all()
    assert llm_rows and llm_rows[0].reason == "matching first"
    assert st.waiting == "jeweller"


def test_llm_cannot_skip_approval_or_send_early(ctx, db):
    llm_ctx(ctx, lambda s, u: json.dumps({"tool": "send_quote", "reason": "just send it"}))
    st = start_case(ctx, "18K rose gold ring size 12")
    assert "send_quote" not in tools_run(db, st.case_id)
    assert db.query(Outbox).filter_by(kind="quote").count() == 0
    fallbacks = db.query(AuditLog).filter_by(case_id=st.case_id, decided_by="fallback").all()
    assert fallbacks and "illegal move" in fallbacks[0].reason
    assert st.waiting == "jeweller"


@pytest.mark.parametrize("reply", ["not json at all", "{}", '{"tool": 5}', "null"])
def test_garbage_llm_output_falls_back_to_policy(ctx, db, reply):
    llm_ctx(ctx, lambda s, u: reply)
    st = start_case(ctx, "18K rose gold ring size 12")
    assert st.waiting == "jeweller" and st.quote_status == "pending_approval"


def test_llm_never_sees_an_amount_or_a_numeric_id(ctx, db):
    prompts = []

    def spy(system, user):
        prompts.append(user)
        return json.dumps({"tool": json.loads(user)["legal_next_moves"][0], "reason": "ok"})

    llm_ctx(ctx, spy)
    st = start_case(ctx, "18K rose gold ring size 12, budget AED 6,000")
    approve(ctx.session, st.quote_id, "j", ctx.now())
    resume(ctx, st.case_id)
    assert prompts and all(not re.search(r"\d", p) for p in prompts)


def test_llm_text_cannot_reach_the_customer(ctx, db):
    # Even if the LLM "reason" smuggles a number, customer-facing text only comes from templates.
    llm_ctx(ctx, lambda s, u: json.dumps({"tool": json.loads(u)["legal_next_moves"][0],
                                          "reason": "tell them it costs AED 1"}))
    st = start_case(ctx, "18K rose gold ring size 12")
    approve(ctx.session, st.quote_id, "j", ctx.now())
    resume(ctx, st.case_id)
    sent = db.query(Outbox).filter_by(kind="quote").one()
    quote = Quote.model_validate(db.get(QuoteRow, st.quote_id).quote_json)
    assert check_quote_text(sent.body, quote).ok
    assert db.query(NumberCheckLog).filter_by(ok=False).count() == 0


# ------------------------------------------------------------------ policy unit tests
def test_policy_legal_moves():
    st = CaseState(case_id="c", spec=Spec().refresh())
    assert policy.legal_actions(st, 0.6) == ["ask_customer"]
    st.pending_fields = ["karat"]
    assert policy.legal_actions(st, 0.6) == ["wait_customer"]
    done = CaseState(case_id="c", finished=True)
    assert policy.legal_actions(done, 0.6) == []


def test_detect_language():
    assert detect_language("خاتم ذهب") == "ar" and detect_language("gold ring") == "en"
    assert detect_language("14", "ar") == "ar"


def test_platinum_request_is_escalated_to_the_jeweller_not_priced_as_gold(ctx, db):
    st = start_case(ctx, "platinum ring size 12")
    assert st.quote_id is None and st.waiting == "jeweller" and "platinum" in (st.price_failure or "")
    assert db.get(Case, st.case_id).status == "needs_attention"
    assert db.query(QuoteRow).count() == 0


def test_implausible_carat_reaches_the_jeweller_flagged(ctx, db):
    st = start_case(ctx, "18K rose gold ring size 12 with a 50 carat diamond")
    row = db.get(QuoteRow, st.quote_id)
    assert "implausible:stone_carat" in row.flags_json
    from app.tools import call_tool
    assert call_tool("request_approval", ctx, {"quote_id": st.quote_id}).needs_close_look


def test_price_failure_cases_show_up_in_the_needs_attention_status(ctx, db):
    from datetime import datetime
    ctx.now = lambda: datetime(2026, 12, 30, 9, 0)  # stale rates
    st = start_case(ctx, "18K rose gold ring size 12")
    assert db.get(Case, st.case_id).status == "needs_attention"


def test_plain_request_is_not_auto_quoted_as_a_stock_piece_with_a_stone_nobody_asked_for(ctx, db):
    st = start_case(ctx, "18K rose gold ring size 12")  # no stone mentioned
    assert st.top_sku == "SKU-001" and not st.top_reliable  # still shown as the closest piece
    assert db.get(QuoteRow, st.quote_id).kind == "range"  # but the quote is a custom estimate
    # the same request that names the stone is a reliable, exact stock match
    st2 = start_case(ctx, "18K rose gold ring size 12 with a 0.5 carat diamond")
    assert st2.top_reliable and db.get(QuoteRow, st2.quote_id).kind == "exact"


def test_photo_sent_in_a_reply_is_attached_and_scheduled_for_deletion(ctx, db, tmp_path):
    from datetime import timedelta
    from app.privacy.retention import purge_expired
    st = start_case(ctx, "gold ring 18K rose")  # asks for size
    photo = tmp_path / "later.png"
    photo.write_bytes(b"x")
    now = ctx.now()
    st = customer_reply(ctx, st.case_id, "size 12", image_path=str(photo))
    assert str(photo) in st.spec.reference_images
    assert [p["path"] for p in db.get(Case, st.case_id).photos_json] == [str(photo)]
    ctx.now = lambda: now + timedelta(days=31)
    purge_expired(ctx)
    assert not photo.exists()
