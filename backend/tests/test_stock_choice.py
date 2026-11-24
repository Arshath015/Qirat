"""The stock-or-custom choice: the customer-facing question, and the three outcomes (custom only, stock only, both)."""
from app.messages.greetings import strip_greeting
import re
from datetime import datetime

import pytest

from app.approval.bundle import bundle_of, decide_bundle
from app.approval.service import ApprovalError, approve, reject
from app.config import Settings
from app.db import models  # noqa: F401
from app.db.base import Base, make_engine, make_session_factory
from app.db.models import JobTicket, Outbox, QuoteBundle, QuoteRow, RateWatch
from app.messages.quick import quick_replies
from app.planner.loop import advance, customer_reply, load_state, resume, start_case
from app.planner.stock_choice import parse_choice, parse_pick
from app.seed import price_book_rows, seed
from app.tools.core import ToolContext
from app.watcher.reprice import accept_quote

NOW = datetime(2026, 11, 15, 12, 0)
REQUEST = "18K rose gold ring size 12"
STOCK = {r.sku: r for r in price_book_rows() if r.sku}
QUESTION_EN = ("We have some similar pieces in stock, or we can make this to your exact spec. "
               "Would you like to see the stock options, a custom quote, or both?")


def make_ctx(tmp_path, **settings):
    engine = make_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    s = make_session_factory(engine)()
    seed(s, NOW)
    return ToolContext(session=s, settings=Settings(stock_choice_enabled=True, **settings), llm=None, now=lambda: NOW,
                       media_dir=tmp_path)


@pytest.fixture
def sctx(tmp_path):
    c = make_ctx(tmp_path)
    yield c
    c.session.close()


def messages(ctx, kind=None):
    q = ctx.session.query(Outbox).order_by(Outbox.id)
    return [m for m in q if kind is None or m.kind == kind]


def quotes(ctx):
    return ctx.session.query(QuoteRow).order_by(QuoteRow.id).all()


def to_pick(ctx, answer="Both", text=REQUEST):
    st = start_case(ctx, text)
    assert st.pending_fields == ["stock_choice"], (st.pending_fields, st.escalation, st.price_failure)
    st = customer_reply(ctx, st.case_id, answer)
    assert st.pending_fields == ["stock_pick"]
    return st


def pick(ctx, st, index=0):
    return customer_reply(ctx, st.case_id, st.stock_options[index]["name_en"])


# ------------------------------------------------------------------ the question
def test_after_matching_and_before_any_quote_the_customer_is_asked_stock_custom_or_both(sctx):
    st = start_case(sctx, REQUEST)
    assert st.pending_fields == ["stock_choice"] and st.waiting == "customer" and st.stock_step == "answer"
    assert quotes(sctx) == []  # nothing is priced for the jeweller yet
    assert strip_greeting(messages(sctx, "question")[-1].body) == QUESTION_EN
    chips = quick_replies(st.pending_fields, None, "en", [], [], st.stock_options)
    assert [c["label"] for c in chips] == ["Stock options", "Custom quote", "Both"]  # a three-way choice, not free text
    assert [parse_choice(c["value"]) for c in chips] == ["stock", "custom", "both"]


def test_the_question_is_asked_in_arabic_with_arabic_choices(sctx):
    st = start_case(sctx, "خاتم ذهب وردي عيار 18 مقاس 12")
    assert st.language == "ar" and st.pending_fields == ["stock_choice"]
    assert "المخزون" in messages(sctx, "question")[-1].body and "أم الاثنين معاً؟" in messages(sctx, "question")[-1].body
    chips = quick_replies(st.pending_fields, None, "ar", [], [], st.stock_options)
    assert [parse_choice(c["value"]) for c in chips] == ["stock", "custom", "both"]


def test_the_offered_pieces_are_priced_similar_and_not_the_wrong_colour(sctx):
    st = start_case(sctx, REQUEST)
    assert 1 <= len(st.stock_options) <= 3
    for o in st.stock_options:
        assert STOCK[o["sku"]].colour == "rose" and STOCK[o["sku"]].piece_type == "ring"  # not a white band for a rose request
        assert o["total"] and o["score"] >= 0.60


@pytest.mark.parametrize("text,expected", [
    ("Show me the stock options", "stock"), ("stock", "stock"), ("what do you have in stock?", "stock"),
    ("A custom quote", "custom"), ("custom please", "custom"), ("made to my exact spec", "custom"),
    ("Both", "both"), ("both please", "both"), ("stock options and a custom quote", "both"),
    ("أرني خيارات المخزون", "stock"), ("عرض سعر مخصص", "custom"), ("الاثنين معاً", "both"), ("كلاهما", "both"),
    ("yes", None), ("size 13", None), ("hmm, not sure", None), ("18K", None),
])
def test_reading_the_answer(text, expected):
    assert parse_choice(text) == expected


def test_reading_which_piece_was_picked():
    opts = [{"sku": "SKU-1001", "name_en": "Rose gold solitaire ring", "name_ar": "خاتم سوليتير ذهب وردي"},
            {"sku": "SKU-1005", "name_en": "Rose gold halo ring", "name_ar": "خاتم هالة ذهب وردي"},
            {"sku": "SKU-1007", "name_en": "Rose gold pink sapphire halo cocktail ring", "name_ar": None}]
    assert parse_pick("Rose gold halo ring", opts) == "SKU-1005"
    assert parse_pick("the halo one: Rose gold pink sapphire halo cocktail ring", opts) == "SKU-1007"  # the longest name wins
    assert parse_pick("خاتم هالة ذهب وردي", opts) == "SKU-1005"
    assert parse_pick("SKU-1001", opts) == "SKU-1001" and parse_pick("the second one", opts) == "SKU-1005"
    assert parse_pick("3", opts) == "SKU-1007" and parse_pick("None of these, a custom quote", opts) == "custom"
    assert parse_pick("I'm not sure", opts) is None


# ------------------------------------------------------------------ branch 1: custom only
def test_custom_only_prices_the_custom_estimate_as_today(sctx):
    st = start_case(sctx, REQUEST)
    st = customer_reply(sctx, st.case_id, "A custom quote")
    assert st.stock_choice == "custom" and st.chosen_sku is None and st.top_reliable is False and st.bundle_id is None
    [q] = quotes(sctx)
    assert q.kind == "range" and q.status == "pending_approval" and not any(f.startswith("bundle:") for f in q.flags_json)
    assert st.waiting == "jeweller"
    assert messages(sctx, "stock_options") == []  # never shown the stock pieces


# ------------------------------------------------------------------ branch 2: stock only
def test_stock_only_shows_the_options_then_prices_that_exact_piece(sctx):
    st = start_case(sctx, REQUEST)
    st = customer_reply(sctx, st.case_id, "Show me the stock options")
    assert st.pending_fields == ["stock_pick"] and quotes(sctx) == []
    assert messages(sctx, "stock_options")[-1].body.startswith("Here are the closest pieces we have in stock")
    chosen = st.stock_options[1]
    st = customer_reply(sctx, st.case_id, chosen["name_en"])
    assert st.pending_fields == ["pick_confirm"] and quotes(sctx) == []  # the piece and its price are read back first
    st = customer_reply(sctx, st.case_id, "yes")
    assert st.chosen_sku == chosen["sku"] and st.bundle_id is None and st.waiting == "jeweller"
    [q] = quotes(sctx)
    assert q.kind == "exact" and q.status == "pending_approval"
    assert q.quote_json["total_low"] == q.quote_json["total_high"] == chosen["total"]  # the exact price that was shown


def test_none_of_these_falls_back_to_the_custom_quote(sctx):
    st = to_pick(sctx, "stock")
    st = customer_reply(sctx, st.case_id, "None of these, a custom quote")
    assert st.stock_choice == "custom" and st.chosen_sku is None
    assert [q.kind for q in quotes(sctx)] == ["range"]


# ------------------------------------------------------------------ branch 3: both
def test_both_prices_two_quotes_and_sends_them_to_approval_as_one_bundle(sctx):
    st = to_pick(sctx, "Both")
    chosen = st.stock_options[0]
    st = customer_reply(sctx, st.case_id, chosen["name_en"])
    assert st.bundle_id and st.bundle_stage == "submitted" and st.waiting == "jeweller"
    custom, stock = quotes(sctx)
    assert (custom.kind, stock.kind) == ("range", "exact")
    assert custom.status == stock.status == "pending_approval"  # both open, neither superseded the other
    assert stock.quote_json["total_low"] == chosen["total"]
    b = ctx_bundle(sctx)
    assert (b.custom_quote_id, b.stock_quote_id, b.stock_sku, b.status) == (custom.id, stock.id, chosen["sku"], "pending")
    assert bundle_of(sctx.session, custom.id).id == bundle_of(sctx.session, stock.id).id == b.id  # one bundle, one case
    assert "bundle:custom" in custom.flags_json and "bundle:stock" in stock.flags_json
    assert messages(sctx, "quote") == []  # nothing reaches the customer before the jeweller decides


def ctx_bundle(ctx):
    [b] = ctx.session.query(QuoteBundle).all()
    return b


def bundled(ctx):
    st = to_pick(ctx, "Both")
    return pick(ctx, st)


def decide(ctx, st, approve_options, **kw):
    decide_bundle(ctx.session, st.bundle_id, "Salim", NOW, approve=approve_options, **kw)
    return resume(ctx, st.case_id)


def test_both_approved_sends_both_and_the_customer_accepts_one(sctx):
    st = bundled(sctx)
    custom, stock = quotes(sctx)
    st = decide(sctx, st, ["custom", "stock"])
    assert [q.status for q in quotes(sctx)] == ["sent", "sent"]
    assert [m.kind for m in messages(sctx) if m.kind in ("quote", "status")][-3:] == ["status", "quote", "quote"]  # intro, then both
    assert "approved both options" in messages(sctx, "status")[-1].body
    assert {m.quote_id for m in messages(sctx, "quote")} == {custom.id, stock.id}  # each with its own PDF/card
    assert st.waiting == "customer" and st.bundle_stage == "sent" and not sctx.session.query(JobTicket).count()
    with pytest.raises(ValueError):
        accept_quote(sctx, st.case_id)  # two options were sent: which one?
    accept_quote(sctx, st.case_id, stock.id)
    st = advance(sctx, st.case_id)
    assert {q.id: q.status for q in quotes(sctx)} == {custom.id: "superseded", stock.id: "accepted"}
    [ticket] = sctx.session.query(JobTicket).all()
    assert ticket.quote_id == stock.id and st.finished and st.outcome == "completed" and st.bundle_id is None


@pytest.mark.parametrize("which", ["custom", "stock"])
def test_only_one_approved_sends_only_that_one_and_continues_as_an_ordinary_quote(sctx, which):
    st = bundled(sctx)
    st = decide(sctx, st, [which])
    by = {("custom" if "bundle:custom" in q.flags_json else "stock"): q for q in quotes(sctx)}
    other = "stock" if which == "custom" else "custom"
    assert by[which].status == "sent" and by[other].status == "rejected"
    assert [m.quote_id for m in messages(sctx, "quote")] == [by[which].id]  # only the approved one reaches the customer
    assert not [m for m in messages(sctx, "status") if "both options" in m.body]
    assert st.bundle_id is None and st.quote_id == by[which].id  # from here: the usual sent-quote path
    assert sctx.session.query(JobTicket).count() == 0  # nothing is ordered until the customer accepts
    assert sctx.session.query(RateWatch).filter_by(quote_id=by[which].id, status="active").count() == 1
    accept_quote(sctx, st.case_id)  # no quote_id needed: there is only one
    assert sctx.session.get(QuoteRow, by[which].id).status == "accepted"
    from app.planner.loop import advance
    advance(sctx, st.case_id)
    assert sctx.session.query(JobTicket).one().quote_id == by[which].id


def test_neither_approved_sends_nothing_and_closes_the_case(sctx):
    st = bundled(sctx)
    st = decide(sctx, st, [], reject_reason="Not what the customer needs")
    assert [q.status for q in quotes(sctx)] == ["rejected", "rejected"]
    assert messages(sctx, "quote") == [] and st.finished and st.outcome == "rejected"


def test_the_acknowledgement_gate_applies_to_each_approved_option(sctx):
    st = bundled(sctx)
    custom, stock = quotes(sctx)
    stock.flags_json = [*stock.flags_json, "unconfirmed:karat"]
    with pytest.raises(ApprovalError, match="unconfirmed:karat"):
        decide_bundle(sctx.session, st.bundle_id, "Salim", NOW, approve=["custom", "stock"])
    assert [q.status for q in quotes(sctx)] == ["pending_approval", "pending_approval"]  # all or nothing
    decide_bundle(sctx.session, st.bundle_id, "Salim", NOW, approve=["custom"])  # the flagged one is not being approved: no gate
    assert quotes(sctx)[0].status == "approved"


def test_a_bundled_quote_cannot_be_decided_or_edited_on_its_own(sctx):
    st = bundled(sctx)
    custom, stock = quotes(sctx)
    with pytest.raises(ApprovalError, match="bundle"):
        approve(sctx.session, custom.id, "Salim", NOW)
    with pytest.raises(ApprovalError, match="bundle"):
        reject(sctx.session, stock.id, "Salim", "no", NOW)
    from app.approval.edit import QuoteEdits, edit_quote
    with pytest.raises(ApprovalError, match="bundle"):
        edit_quote(sctx, custom.id, "Salim", QuoteEdits(karat=22))
    with pytest.raises(ApprovalError, match="already been decided"):
        decide(sctx, st, ["custom"])
        decide_bundle(sctx.session, st.bundle_id, "Salim", NOW, approve=["stock"])


# ------------------------------------------------------------------ the single-quote path stays the default
def test_an_unrelated_reply_to_the_question_means_not_engaged_and_the_plain_path_runs(sctx):
    st = start_case(sctx, REQUEST)
    st = customer_reply(sctx, st.case_id, "actually make it size 13")
    assert st.stock_choice == "skipped" and st.stock_step == "done" and st.pending_fields == []
    assert st.spec.size.value.number == 13  # the reply was still read as a normal message
    [q] = quotes(sctx)
    assert q.status == "pending_approval" and not any(f.startswith("bundle:") for f in q.flags_json) and st.bundle_id is None
    assert messages(sctx, "stock_options") == []


def test_an_unclear_pick_also_falls_back_to_the_plain_path(sctx):
    st = to_pick(sctx, "stock")
    st = customer_reply(sctx, st.case_id, "hmm let me think")
    assert st.stock_choice == "skipped" and st.chosen_sku is None
    [q] = quotes(sctx)
    assert q.status == "pending_approval"


def test_the_feature_can_be_switched_off_and_then_nothing_changes(tmp_path):
    ctx = make_ctx(tmp_path)
    ctx.settings.stock_choice_enabled = False
    st = start_case(ctx, REQUEST)
    assert st.pending_fields == [] and st.stock_step is None and len(quotes(ctx)) == 1
    assert quotes(ctx)[0].status == "pending_approval" and messages(ctx, "question") == []


def test_nothing_is_asked_when_no_stock_piece_is_similar_enough(tmp_path):
    ctx = make_ctx(tmp_path, stock_choice_min_score=0.99)
    st = start_case(ctx, REQUEST)
    assert st.stock_step == "done" and st.stock_options == [] and len(quotes(ctx)) == 1
    assert not [m for m in messages(ctx) if m.body == QUESTION_EN]


def test_every_new_customer_message_is_free_of_digits_and_passes_through_the_number_check(sctx):
    to_pick(sctx, "Both")
    for kind in ("question", "stock_options"):
        for m in messages(sctx, kind):
            assert not re.search(r"\d", m.body), m.body
