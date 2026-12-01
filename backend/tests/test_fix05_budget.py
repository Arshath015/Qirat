"""Fix 5 (F2.3): 'somewhere around 6 or 7' (a ring size) was stored as budget_aed 6, then raised a false over_budget flag."""
import json
from decimal import Decimal as D

import pytest

from app.config import Settings
from app.db.models import Case, Outbox, QuoteRow
from app.llm.fake import FakeLLM
from app.planner.loop import customer_reply, save_state, start_case
from app.spec.extract import extract
from app.spec.rules import (
    extract_budget, extract_budget_range, extract_budget_scope, extract_multi_piece_sizes,
    has_foreign_currency,
    extract_rules, extract_target_weight_g, parse_answer, prepare,
)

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


def test_foreign_currency_budget_is_not_silently_recorded_as_aed():
    text = "my budget is about $1500"
    assert has_foreign_currency(text)
    assert extract_budget(text) is None


@pytest.mark.parametrize(("text", "expected"), [
    ("the ring should weigh about 5 grams, so like 0.18 oz", D(5)),
    ("I want it around 5 grams, but my old ring was 8 grams", D(5)),
])
def test_target_weight_ignores_equivalent_units_and_old_ring_references(text, expected):
    assert extract_target_weight_g(text) == expected


@pytest.mark.parametrize("text", [
    "under a budget of 6 to 7k",
    "budget AED 6k to 7k",
    "budget is AED 6,000 to AED 7,000",
])
def test_budget_ranges_keep_both_bounds_and_use_the_upper_bound(text):
    assert extract_budget_range(prepare(text)) == (D(6000), D(7000))
    assert extract_budget(text) is None


def test_budget_range_is_recorded_and_used_as_a_ceiling(ctx, db):
    state = start_case(ctx, "I'm looking for a diamond ring")
    assert "karat" in state.pending_fields

    state = customer_reply(ctx, state.case_id, "my budget is 5000 to 6000 AED")
    assert "budget_range" not in state.pending_fields
    assert state.spec.budget_aed.value == D(6000)
    assert state.spec.budget_scope == "total"
    assert state.budget_range_candidates == ["5000", "6000"]


def test_extracted_budget_range_bypasses_generic_multi_value_clarification(ctx, db):
    state = start_case(ctx, "I want a gold ring")
    ctx.settings = ctx.settings.model_copy(update={"llm_provider": "groq", "planner_use_llm": False})
    ctx.llm = FakeLLM([json.dumps({
        "budget_aed": "6000",
        "multiple_values": [{
            "field": "budget_aed",
            "values": ["5000", "6000"],
            "relation": "range",
        }],
    })])

    state = customer_reply(ctx, state.case_id, "my budget is 5000 to 6000 AED")

    assert state.budget_range_candidates == ["5000", "6000"]
    assert state.spec.budget_aed.value == D(6000)
    assert "budget_aed" not in state.pending_fields
    questions = db.query(Outbox).filter_by(case_id=state.case_id, kind="question").all()
    assert not any("more than one value" in question.body.lower() for question in questions)


def test_budget_range_is_stored_on_the_initial_message(ctx):
    state = start_case(ctx, "I want a diamond ring; my budget is 5000 to 6000 AED")
    assert "budget_range" not in state.pending_fields
    assert state.spec.budget_aed.value == D(6000)
    assert state.budget_range_candidates == ["5000", "6000"]


def test_followup_does_not_discard_a_recorded_budget_range(ctx):
    state = start_case(ctx, "I want a diamond ring")
    state = customer_reply(ctx, state.case_id, "budget of 6 to 7k")
    state = customer_reply(ctx, state.case_id, "whatever")
    assert state.spec.budget_aed.value == D(7000)
    assert state.budget_range_candidates == ["6000", "7000"]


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


def test_each_budget_scope_and_compact_answer_are_preserved():
    assert extract_budget_scope("maybe within 7k each") == "per_piece"
    sp = extract("a ring, maybe within 7k each", llm=None, settings=S).spec
    assert sp.budget_aed.value == D("7000") and sp.budget_scope == "per_piece"
    assert parse_answer("budget_aed", "7k each") == D("7000")


@pytest.mark.parametrize("text", ["green one", "the green one"])
def test_a_colour_reference_is_not_a_one_carat_answer(text):
    assert parse_answer("stone_carat", text) is None


def test_explicit_one_carat_and_standalone_one_remain_valid_answers():
    assert parse_answer("stone_carat", "one") == D("1")
    assert parse_answer("stone_carat", "one carat") == D("1")


def test_two_rings_with_individual_sizes_are_extracted_without_treating_one_as_a_number():
    assert extract_multi_piece_sizes("well i need 2 ring, one is 6 and another is 7") == (2, [D("6"), D("7")])
    assert extract_multi_piece_sizes("one is 6 another is 7") == (2, [D("6"), D("7")])
    assert extract_multi_piece_sizes(
        "I need one ring size 7 for me and another size 5 for my partner"
    ) == (2, [D("7"), D("5")])


def test_like_the_photo_does_not_guess_a_stone_and_accepts_a_later_choice(ctx, db):
    state = start_case(ctx, "18K rose gold ring")
    case = db.get(Case, state.case_id)
    state.image_path = "reference.png"
    state.pending_fields = ["stone_type"]
    save_state(ctx, case, state)

    state = customer_reply(ctx, state.case_id, "idk what is in the image, i want it like that")
    reply = db.query(Outbox).filter_by(case_id=state.case_id).order_by(Outbox.id.desc()).first().body
    assert "photo" in reply and "stone" in reply and state.pending_fields == ["stone_type"]
    assert state.escalation is None

    state = customer_reply(ctx, state.case_id, "emerald")
    assert state.spec.centre_stone().type == "emerald"
    assert state.pending_fields != ["stone_type"]


def test_case2_end_to_end_has_no_budget_and_no_false_over_budget_flag(ctx, db):
    st = start_case(ctx, CASE2_FIRST.replace("Something like this", "Something like this ring") + " With a 0.5 carat diamond.")
    assert not st.spec.budget_aed.present  # "nothing specific in mind for price"
    st = customer_reply(ctx, st.case_id, CASE2_REPLY)
    st = customer_reply(ctx, st.case_id, "ok size 7 then. diamond in the middle maybe half a carat?")
    assert not st.spec.budget_aed.present
    for q in db.query(QuoteRow).filter_by(case_id=st.case_id):
        assert not any(f.startswith(("over_budget", "may_exceed")) for f in (q.flags_json or []))
