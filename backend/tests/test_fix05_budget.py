"""Fix 5 (F2.3): 'somewhere around 6 or 7' (a ring size) was stored as budget_aed 6, then raised a false over_budget flag."""
import json
from decimal import Decimal as D

import pytest

from app.config import Settings
from app.db.models import QuoteRow
from app.llm.fake import FakeLLM
from app.planner.loop import customer_reply, start_case
from app.spec.extract import extract
from app.spec.rules import extract_budget, extract_rules, parse_answer, prepare

S = Settings()
CASE2_FIRST = ("Something like this but in full rose gold, no white gold parts. For an anniversary, nothing specific in "
               "mind for price.")
CASE2_REPLY = "hmm 18k probably? no idea about size, somewhere around 6 or 7"


@pytest.mark.parametrize("text", ["somewhere around 6 or 7", CASE2_REPLY, CASE2_FIRST, "around 7", "my size is around 7",
                                  "maybe 6", "حوالي ٦ أو ٧", "under 7", "18k, size 6 or 7"])
def test_text_without_a_money_signal_is_never_a_budget(text):
    assert extract_budget(prepare(text)) is None
    assert extract_rules(text)["budget_aed"] is None


@pytest.mark.parametrize("text, amount", [
    ("I love this one, can the centre stone be a bit smaller? Budget around AED 5,000.", 5000),
    ("around 5000 dirhams", 5000), ("under 6,000", 6000), ("budget 6000", 6000), ("AED 5k", 5000), ("up to 7k", 7000),
    ("ميزانيتي ٦٠٠٠ درهم", 6000), ("أقل من ٣٠٠٠ درهم", 3000), ("budget is AED 8,500", 8500),
])
def test_real_budget_phrasings_still_work(text, amount):
    assert extract_budget(prepare(text)) == D(amount)


def test_a_bare_number_in_a_size_question_does_not_become_a_budget():
    sp0 = extract("a rose gold ring in 18K", llm=None, settings=S).spec
    for reply in ("somewhere around 6 or 7", "around 7", "maybe 7", "7"):
        sp = extract(reply, llm=None, settings=S, existing=sp0, asked=["size"]).spec
        assert not sp.budget_aed.present, reply


def test_the_model_cannot_invent_a_budget_from_a_size_either():
    llm = FakeLLM([json.dumps({"budget_aed": 6})])  # what a model might read into "around 6 or 7"
    sp0 = extract("a rose gold ring in 18K", llm=None, settings=S).spec
    sp = extract(CASE2_REPLY, llm=llm, settings=S, existing=sp0, asked=["size"]).spec
    assert not sp.budget_aed.present
    llm2 = FakeLLM([json.dumps({"budget_aed": 5000})])
    ok = extract("a ring, budget AED 5,000", llm=llm2, settings=S).spec  # but a stated one is kept
    assert ok.budget_aed.value == D("5000") and ok.budget_aed.confidence == 0.9


def test_a_bare_number_answers_the_budget_question_only_when_that_was_the_question():
    assert parse_answer("budget_aed", "5000") == D("5000")
    assert parse_answer("budget_aed", "7") is None  # too small to be a budget
    assert parse_answer("size", "7").number == D("7")


def test_case2_end_to_end_has_no_budget_and_no_false_over_budget_flag(ctx, db):
    st = start_case(ctx, CASE2_FIRST.replace("Something like this", "Something like this ring") + " With a 0.5 carat diamond.")
    assert not st.spec.budget_aed.present  # "nothing specific in mind for price"
    st = customer_reply(ctx, st.case_id, CASE2_REPLY)
    st = customer_reply(ctx, st.case_id, "ok size 7 then. diamond in the middle maybe half a carat?")
    assert not st.spec.budget_aed.present
    for q in db.query(QuoteRow).filter_by(case_id=st.case_id):
        assert not any(f.startswith(("over_budget", "may_exceed")) for f in (q.flags_json or []))
