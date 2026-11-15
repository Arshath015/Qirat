"""Fix 1 (F1.1, F1.4, F1.5, F3.4): hedged answers are never trusted at 0.9. Phrases are copied from test-data/FINDINGS.md."""
import json
from decimal import Decimal as D

import pytest

from app.config import Settings
from app.db.models import Outbox, QuoteRow
from app.llm.fake import FakeLLM
from app.planner.loop import customer_reply, start_case
from app.spec.extract import extract
from app.spec.hedge import clause_flags, hedged_tokens, message_hedged
from app.spec.schema import HEDGE_CAP

S = Settings()
FIRM_ASK = S.ask_below_confidence

CASE1_FIRST = "I love this ring, can the centre stone be a bit smaller? Budget around AED 5,000."
CASE1_REPLY = "18 I think? And my size is maybe 7, not totally sure"
CASE2_REPLY = "hmm 18k probably? no idea about size, somewhere around 6 or 7"
CASE2_CARAT = "ok size 7 then. diamond in the middle maybe half a carat?"
CASE3_REPLY = "ما أدري، يمكن 18؟ والميزانية ما حددتها"


# ------------------------------------------------------------------ detection
@pytest.mark.parametrize("text", [CASE1_REPLY, CASE2_REPLY, "18 I think?", "maybe 7", "probably 18k", "half a carat?",
                                  "ما أدري، يمكن 18؟", "يمكن ١٨", "تقريبا ٧"])
def test_hedged_phrasings_are_detected(text):
    assert message_hedged(text)


@pytest.mark.parametrize("text", ["18K, size 12", "size 7", "yes, 22", "I want a rose gold ring in 18K please", "خاتم ذهب عيار ١٨ مقاس ١٢",
                                  "an English polish"])
def test_firm_phrasings_are_not_hedged(text):
    assert not message_hedged(text)


def test_hedges_apply_clause_by_clause():
    assert hedged_tokens("18K, size maybe 7", [r"18(?:\s*k)?"]) is False  # the karat clause is firm
    assert hedged_tokens("18K, size maybe 7", ["7"]) is True
    assert hedged_tokens(CASE1_REPLY, ["18"]) is True and hedged_tokens(CASE1_REPLY, ["7"]) is True
    flags = dict(clause_flags(CASE1_REPLY))
    assert all(flags.values())  # "not totally sure" hedges the clause before it


def test_around_does_not_hedge_a_budget_but_does_hedge_a_size():
    assert hedged_tokens("Budget around AED 5,000", ["5,000"], soft=False) is False
    assert hedged_tokens("size around 7", ["7"], soft=True) is True


# ------------------------------------------------------------------ extraction
def test_18_i_think_is_capped_below_the_ask_threshold_not_0_9():
    sp0 = extract("a rose gold ring", llm=None, settings=S).spec
    sp = extract("18 I think?", llm=None, settings=S, existing=sp0, asked=["karat"]).spec
    assert sp.karat.value == 18 and sp.karat.hedged
    assert sp.karat.confidence <= HEDGE_CAP < FIRM_ASK
    assert "unconfirmed:karat" in sp.flags and "karat" in sp.needs_question()


def test_the_llm_cannot_launder_a_hedge_into_confidence():
    llm = FakeLLM([json.dumps({"karat": 18})])
    sp0 = extract("a rose gold ring", llm=None, settings=S).spec
    sp = extract("18 I think?", llm=llm, settings=S, existing=sp0, asked=["karat"]).spec
    assert sp.karat.value == 18 and sp.karat.confidence <= HEDGE_CAP and sp.karat.hedged  # was 0.9 "stated" in the live run


def test_18k_probably_in_a_first_message_is_hedged_but_firm_fields_are_not():
    sp = extract("hmm 18k probably? Something in rose gold, size 12", llm=None, settings=S).spec
    assert sp.karat.hedged and sp.karat.confidence <= HEDGE_CAP
    assert sp.colour.confidence == 0.9 and not sp.colour.hedged
    assert sp.size.confidence == 0.9 and not sp.size.hedged


def test_a_hedged_size_is_kept_as_unconfirmed_not_dropped():
    sp0 = extract("a rose gold ring", llm=None, settings=S).spec  # karat and size both still open, as in case 1
    sp = extract(CASE1_REPLY, llm=None, settings=S, existing=sp0, asked=["karat", "size"]).spec
    assert sp.size.value.number == D("7") and sp.size.hedged and sp.size.confidence <= HEDGE_CAP  # F1.5: was dropped (null)
    assert sp.karat.value == 18 and sp.karat.hedged  # the hedged "18" does not replace nothing, it is just unconfirmed


def test_two_candidates_are_not_an_answer():
    sp0 = extract("a rose gold ring in 18K", llm=None, settings=S).spec
    sp = extract("somewhere around 6 or 7", llm=None, settings=S, existing=sp0, asked=["size"]).spec
    assert not sp.size.present  # neither 6 nor 7 is picked for the customer
    sp1 = extract("a rose gold ring", llm=None, settings=S).spec
    sp2 = extract(CASE2_REPLY, llm=None, settings=S, existing=sp1, asked=["karat", "size"]).spec
    assert not sp2.size.present and sp2.karat.value == 18 and sp2.karat.hedged


def test_maybe_half_a_carat_is_a_hedged_half_carat():
    sp0 = extract("18K rose gold ring size 12 with a diamond", llm=None, settings=S).spec
    sp = extract("maybe half a carat?", llm=None, settings=S, existing=sp0, answering_field="stone_carat").spec
    centre = sp.stones.value[0]
    assert centre.carat_each == D("0.5") and sp.stones.hedged and sp.stones.confidence <= HEDGE_CAP
    assert "unconfirmed:stones" in sp.flags and "stone_carat" in sp.needs_question()


def test_a_firm_answer_is_still_firm_and_a_firm_budget_phrase_is_not_a_hedge():
    sp0 = extract("a rose gold ring", llm=None, settings=S).spec
    sp = extract("18K", llm=None, settings=S, existing=sp0, answering_field="karat").spec
    assert sp.karat.confidence == 1.0 and not sp.karat.hedged
    b = extract("a ring, budget around AED 5,000", llm=None, settings=S).spec
    assert b.budget_aed.value == D("5000") and b.budget_aed.confidence == 0.9 and not b.budget_aed.hedged


# ------------------------------------------------------------------ the conversation (exact phrases)
def asked_bodies(db):
    return [m.body for m in db.query(Outbox).filter_by(kind="question").order_by(Outbox.id)]


def test_case1_hedged_answers_get_a_confirm_question_not_a_quote(ctx, db):
    st = start_case(ctx, CASE1_FIRST)
    assert st.pending_fields == ["karat"]  # one field per message
    st = customer_reply(ctx, st.case_id, CASE1_REPLY)
    assert st.spec.karat.hedged and st.spec.size.hedged and st.spec.size.value.number == D("7")
    assert st.quote_id is None  # nothing is priced off unconfirmed values
    assert st.confirming == ["karat"]  # the karat is read back first, alone
    last = asked_bodies(db)[-1]
    assert "18K" in last and "7" not in last and "sure" in last.lower()  # reads their own value back
    st = customer_reply(ctx, st.case_id, "yes")
    assert st.confirming == ["size"] and "7" in asked_bodies(db)[-1]  # then the size, in its own message


def test_yes_confirms_exactly_what_was_read_back(ctx, db):
    st = start_case(ctx, CASE1_FIRST)
    st = customer_reply(ctx, st.case_id, CASE1_REPLY)
    st = customer_reply(ctx, st.case_id, "yes")  # confirms the karat that was read back, and only that
    assert st.spec.karat.confidence == 1.0 and st.spec.karat.source.value == "customer_answer" and not st.spec.karat.hedged
    assert st.spec.size.hedged and st.spec.size.confidence < 0.6
    st = customer_reply(ctx, st.case_id, "yes")  # now the size
    assert st.spec.size.confidence == 1.0 and not st.spec.size.hedged


def test_yes_maybe_is_not_a_confirmation(ctx, db):
    st = start_case(ctx, CASE1_FIRST)
    st = customer_reply(ctx, st.case_id, CASE1_REPLY)
    st = customer_reply(ctx, st.case_id, "yes maybe")
    assert st.spec.karat.hedged  # still unconfirmed


def test_a_correction_replaces_the_hedged_value(ctx, db):
    st = start_case(ctx, CASE1_FIRST)
    st = customer_reply(ctx, st.case_id, CASE1_REPLY)
    st = customer_reply(ctx, st.case_id, "no, 22K")
    assert st.spec.karat.value == 22 and st.spec.karat.confidence >= 0.9 and not st.spec.karat.hedged


def test_hedged_value_proceeds_to_the_jeweller_flagged_after_the_asks_are_used_up_not_escalated(ctx, db):
    st = start_case(ctx, "I love this 18K rose gold ring with a 0.5 carat diamond, size maybe 7")
    assert st.spec.size.hedged and "size" in st.pending_fields
    for reply in ("not sure", "dunno"):
        st = customer_reply(ctx, st.case_id, reply)
    assert st.pending_fields == ["budget_aed"]  # Fix 9: the optional budget comes last, alone, once
    st = customer_reply(ctx, st.case_id, "no budget in mind")
    # F1.5: this used to escalate as customer_did_not_answer:size with no quote; now the jeweller gets it, flagged
    assert st.escalation is None and st.waiting == "jeweller" and st.quote_status == "pending_approval"
    flags = db.get(QuoteRow, st.quote_id).flags_json
    assert "unconfirmed:size" in flags


def test_case3_arabic_maybe_18_is_unconfirmed_and_the_confirm_question_is_in_arabic(ctx, db):
    st = start_case(ctx, "خاتم ذهب وردي مقاس 14")
    assert st.language == "ar" and "karat" in st.pending_fields
    st = customer_reply(ctx, st.case_id, CASE3_REPLY)
    assert st.spec.karat.value == 18 and st.spec.karat.hedged and st.spec.karat.confidence <= HEDGE_CAP
    assert not st.spec.budget_aed.present  # "I haven't set a budget" is not a budget
    last = asked_bodies(db)[-1]
    assert "للتأكد" in last and "١٨" in last  # confirm question, in Arabic, with the customer's own number


def test_a_hedge_in_one_sentence_does_not_spill_into_firm_sentences(ctx, db):
    st = start_case(ctx, "18K rose gold ring size 12. Diamond in the middle, maybe 0.5 carat.")
    assert not st.spec.karat.hedged and not st.spec.size.hedged  # the firm sentence stays firm
    assert st.spec.stones.hedged and "stone_carat" in st.pending_fields  # only the diamond is unconfirmed
    assert st.quote_id is None
