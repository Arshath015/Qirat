"""LLM understanding and LLM-written replies, with the rule that no number comes from the model."""
from app.messages.greetings import strip_greeting
import json
from decimal import Decimal as D

import pytest

from app.config import Settings
from app.db.models import AuditLog, Case, Inbox, NumberCheckLog, Outbox, QuoteRow
from app.llm.fake import FakeLLM
from app.llm.talk import compose, number_words_in, validate_generated
from app.messages import templates as T
from app.messages.quick import quick_replies
from app.planner import confirm
from app.planner.loop import customer_reply, save_state, start_case
from app.pricing.suggest import suggest_centre_carat, stone_request_for_fit
from app.pricing.types import StoneRequest
from app.spec.extract import extract
from app.spec.rules import extract_rules, is_affirmative, parse_answer
from app.tools.impl import AskIn, ask_customer

S = Settings(llm_talk=True)  # the opt-in rewording is what these cover
SENTENCE = "I want something like this, but can you make the centre stone a bit smaller? Budget around AED 5,000"


# ------------------------------------------------------------------ validation of model text
@pytest.mark.parametrize("text, offered, required, why", [
    ("Your total is 5000 dirhams.", set(), set(), "digit"),
    ("The total is {total}, a 10% saving.", {"total"}, {"total"}, "digit"),
    ("That comes to five thousand dirhams.", set(), set(), "number word"),
    ("Total {total} and {secret}.", {"total"}, {"total"}, "unknown placeholder"),
    ("Thanks, your quote is ready.", {"total"}, {"total"}, "missing required"),
    ("See https://evil.example for the price {total}", {"total"}, {"total"}, "link"),
    ("**Great** news {total}", {"total"}, {"total"}, "markup"),
    ("", set(), set(), "empty"),
])
def test_model_text_that_breaks_the_rules_is_rejected(text, offered, required, why):
    assert validate_generated(text, offered, required) is not None, why


def test_clean_text_with_placeholders_is_accepted():
    assert validate_generated("Lovely choice. Your total is {total} including VAT.", {"total", "ref"}, {"total"}) is None


def test_the_word_one_is_allowed_but_real_number_words_are_not():
    assert not number_words_in("Would you like that, or a different one?")
    assert number_words_in("about two hundred") and number_words_in("fifty")


def test_arabic_number_words_match_whole_words_only():
    assert number_words_in("السعر ألف درهم") and number_words_in("نحو خمسة")
    assert not number_words_in("هل تستخدم الدفع الإلكتروني؟")  # 'ست' sits inside ordinary words
    assert not number_words_in("يسعدنا أن نساعدك في اختيار القطعة")


def test_questions_in_the_draft_must_survive_and_none_may_be_added():
    draft = "Which karat? What is your ring size?"
    assert validate_generated("Which karat would you like?", set(), set(), draft) == "dropped a question from the draft"
    assert "does not ask" in validate_generated("Which karat? What size? Anything else?", set(), set(), draft)
    assert validate_generated("Happy to help. Which karat do you prefer? And your ring size?", set(), set(), draft) is None


# ------------------------------------------------------------------ compose
def composer(reply, **kw):
    llm = FakeLLM(reply) if callable(reply) else FakeLLM([json.dumps({"text": r}) for r in reply])
    out = compose(llm, S, purpose="p", lang="en", fallback="FALLBACK", slots={"total": "6,130.69"},
                  meanings={"total": "the total"}, required={"total"}, allowed_numbers=[D("6130.69")], **kw)
    return out, llm


def test_compose_fills_placeholders_with_code_made_values():
    out, llm = composer(["Here you go: the total is {total} including VAT."])
    assert out.by == "llm" and out.text == "Here you go: the total is 6,130.69 including VAT."
    assert "draft" in json.loads(llm.calls[0]["user"])


def test_a_digit_in_the_first_try_is_retried_once_with_the_reason():
    out, llm = composer(["Total 5,999.00 only!", "The total is {total}."])
    assert out.by == "llm" and out.text == "The total is 6,130.69."
    assert "contains a digit" in llm.calls[1]["user"]


def test_invalid_primary_wording_retries_with_the_fallback_model():
    class ModelRecordingLLM(FakeLLM):
        def __init__(self):
            super().__init__([json.dumps({"text": "Total 1."}),
                              json.dumps({"text": "The total is {total}."})])
            self.models = []

        def generate_json(self, system, user, *, model=None, image=None, image_mime="image/jpeg", temperature=None):
            self.models.append(model)
            return super().generate_json(system, user, model=model, image=image, image_mime=image_mime,
                                         temperature=temperature)

    llm = ModelRecordingLLM()
    out = compose(llm, S, purpose="p", lang="en", fallback="FALLBACK", slots={"total": "6,130.69"},
                  meanings={"total": "the total"}, required={"total"}, allowed_numbers=[D("6130.69")])
    assert out.by == "llm" and out.text == "The total is 6,130.69."
    assert llm.models == [S.llm_primary_model, S.llm_fallback_model]


def test_two_bad_tries_fall_back_to_the_template():
    out, _ = composer(["Total 1.", "Pay five thousand."])
    assert out.by == "template" and out.text == "FALLBACK" and "rejected" in out.why


def test_provider_failure_falls_back_to_the_template():
    from app.llm.base import LLMProviderError

    def boom(system, user):
        raise LLMProviderError("down")
    out, _ = composer(boom)
    assert out.by == "template" and out.text == "FALLBACK"


def test_no_llm_or_talk_switched_off_uses_the_template():
    assert compose(None, S, purpose="p", lang="en", fallback="F", slots={}, meanings={}).by == "template"
    off = Settings(llm_talk=False)
    assert compose(FakeLLM([]), off, purpose="p", lang="en", fallback="F", slots={}, meanings={}).by == "template"


def test_json_in_code_fences_is_understood():
    llm = FakeLLM(["```json\n" + json.dumps({"text": "Total {total}."}) + "\n```"])
    out = compose(llm, S, purpose="p", lang="en", fallback="F", slots={"total": "1.00"}, meanings={},
                  required={"total"}, allowed_numbers=[D("1")])
    assert out.by == "llm" and out.text == "Total 1.00."


# ------------------------------------------------------------------ understanding the customer's sentence
def test_rules_understand_the_stone_change_and_the_budget():
    r = extract_rules(SENTENCE)
    assert r["centre_stone_change"] == "smaller" and r["budget_aed"] == D("5000")
    assert extract_rules("make the centre stone bigger")["centre_stone_change"] == "larger"
    assert extract_rules("الحجر الرئيسي اصغر")["centre_stone_change"] == "smaller"
    assert extract_rules("plain 18K ring")["centre_stone_change"] is None


def test_llm_reads_the_photo_and_the_sentence_with_lower_confidence_than_the_customers_words():
    llm = FakeLLM([json.dumps({"piece_type": "ring", "colour": "rose", "karat": None,
                               "stones": [{"type": "diamond", "count": 1, "role": "center"}],
                               "style_notes": "solitaire", "budget_aed": 5000, "centre_stone_change": "smaller"})])
    sp = extract(SENTENCE, llm=llm, settings=S, image=b"\x89PNG-not-decoded").spec
    assert sp.piece_type.value == "ring" and sp.piece_type.source.value == "photo" and sp.piece_type.confidence == 0.6
    assert sp.budget_aed.value == D("5000") and sp.budget_aed.confidence == 0.9  # stated in the words
    assert sp.centre_stone_change.value == "smaller" and sp.stones.value[0].type == "diamond"
    assert not sp.karat.present and "karat" in sp.needs_question()  # a photo never gives the karat
    assert llm.calls[0]["image"] is True


def test_the_llm_sees_what_is_known_and_what_was_just_asked():
    llm = FakeLLM([json.dumps({"karat": 18})])
    sp0 = extract("a ring", llm=None, settings=S).spec
    extract("eighteen carat gold please", llm=llm, settings=S, existing=sp0, asked=["karat"], suggestion=None)
    prompt = llm.calls[0]["user"]
    assert "Already known: piece_type=ring" in prompt and "just asked the customer about: karat" in prompt


def test_llm_classifies_direct_questions_using_the_conversation_context():
    llm = FakeLLM([json.dumps({"message_intent": "question", "question_topic": "price"})])
    result = extract("what would this ring cost?", llm=llm, settings=S,
                     existing=extract("18K gold ring", llm=None, settings=S).spec)
    assert result.message_intent == "question"
    assert result.question_topic == "price"


def test_llm_failure_does_not_convert_rate_query_karats_into_a_product_choice():
    existing = extract("gold ring", llm=None, settings=S).spec
    result = extract(
        "what is today's price for 24 and 22K?",
        llm=FakeLLM([]),
        settings=S,
        existing=existing,
        asked=["karat"],
    )

    assert not result.spec.karat.present
    assert not result.spec.karat_candidates and not result.spec.karat_options


def test_model_selected_next_question_uses_eligible_fields_not_a_fixed_sequence(ctx):
    state = start_case(ctx, "gold ring")
    candidates = state.spec.needs_question(ctx.settings.ask_below_confidence)
    assert len(candidates) > 1 and "size" in candidates

    ctx.settings = ctx.settings.model_copy(update={
        "llm_provider": "groq", "planner_use_llm": True, "llm_talk": False,
    })
    ctx.llm = FakeLLM([json.dumps({"field": "size"})])
    out = ask_customer(ctx, AskIn(spec=state.spec, customer_said="I am still deciding"))

    assert out.questions[0].field == "size"
    assert out.selected_by == "llm"
    assert len(ctx.llm.calls) == 1


def test_hypothetical_questions_do_not_change_the_confirmed_spec():
    original = extract("18K rose gold ring size 7", llm=None, settings=S).spec
    llm = FakeLLM([json.dumps({"message_intent": "question", "question_topic": "options", "colour": "white"})])
    result = extract("Would white gold suit me better?", llm=llm, settings=S, existing=original)
    assert result.spec.colour.value == "rose"
    assert result.message_intent == "question"


def test_a_field_answer_before_a_side_question_is_not_dropped():
    original = extract("22K gold ring size US 7 with a diamond", llm=None, settings=S).spec
    llm = FakeLLM([json.dumps({
        "message_intent": "question", "contains_question": True, "question_topic": "other",
    })])
    result = extract(
        "white gold -- also, do you engrave rings?",
        llm=llm,
        settings=S,
        existing=original,
        asked=["colour"],
    )
    assert result.spec.colour.value == "white"
    assert result.message_intent == "question"


def test_implicit_agreement_inside_a_reflective_confirmation_is_accepted():
    assert confirm.read_reply(
        "white gold's always been my favorite honestly, so yeah let's do that"
    ) == "yes"


def test_an_unstructured_customer_style_change_is_carried_into_the_spec():
    original = extract("18K gold ring", llm=None, settings=S).spec
    llm = FakeLLM([json.dumps({"message_intent": "modification", "style_notes": "a lower profile setting"})])
    result = extract("please make the setting lower profile", llm=llm, settings=S, existing=original)
    assert result.spec.style_notes.source.value == "customer_modification"
    assert "lower profile" in result.spec.style_notes.value


def test_a_budget_the_model_invents_is_not_trusted_as_stated():
    llm = FakeLLM([json.dumps({"budget_aed": 9000})])
    sp = extract("a ring", llm=llm, settings=S).spec
    assert not sp.budget_aed.present  # a number the customer never wrote next to money is not a budget


def test_centre_stone_change_without_a_known_stone_asks_which_stone():
    sp = extract("18K rose gold ring size 12, make the centre stone smaller", llm=None, settings=S).spec
    assert sp.needs_question() == ["stone_type"]
    sp2 = extract("ruby", llm=None, settings=S, existing=sp, answering_field="stone_type").spec
    assert sp2.stones.value[0].type == "ruby" and sp2.needs_question() == ["stone_carat"]
    assert parse_answer("stone_type", "a diamond please") == "diamond"


@pytest.mark.parametrize("opening", [
    "im looking for a 24k gold ring with some extra like ruby or diamond in it",
    "im looking for a 22k gold ring with some ruby or diamond in it",
])
def test_ruby_or_diamond_is_kept_as_a_choice_before_stone_sizing(ctx, db, opening):
    st = start_case(ctx, opening)
    assert st.pending_fields == ["stone_type"]
    assert st.spec.stone_type_candidates == ["ruby", "diamond"]
    question = db.query(Outbox).filter_by(case_id=st.case_id).order_by(Outbox.id.desc()).first().body.lower()
    assert "ruby" in question and "diamond" in question and "both" in question

    st = customer_reply(ctx, st.case_id, "ruby, diamond")
    assert st.pending_fields == ["stone_type"] and st.spec.centre_stone().type == "unknown"
    question = db.query(Outbox).filter_by(case_id=st.case_id).order_by(Outbox.id.desc()).first().body.lower()
    assert "ruby" in question and "diamond" in question and "only one" in question

    st = customer_reply(ctx, st.case_id, "diamond")
    assert st.spec.centre_stone().type == "diamond"
    assert st.spec.stone_type_candidates == []
    assert st.pending_fields == ["size"]


def test_unplaced_ruby_and_diamond_are_not_silently_assigned_to_different_roles(ctx, db):
    st = start_case(ctx, "im looking for a ruby diamond, u got anything?")
    assert st.spec.stone_type_candidates == ["ruby", "diamond"]
    assert st.spec.centre_stone().type == "unknown"
    assert not any(stone.role == "side" for stone in st.spec.stones.value)

    st = customer_reply(ctx, st.case_id, "sorry i didnt mention it, im looking for ruby ring")
    assert st.spec.piece_type.value == "ring"
    assert st.spec.centre_stone().type == "ruby"
    assert st.spec.stone_type_candidates == []
    assert st.pending_fields == ["karat"]


def test_llm_cannot_infer_side_stone_placement_from_two_unplaced_stone_names():
    from app.spec.extract import RawSpec, _fill_from_llm, _from_rules

    raw = RawSpec(stones=[
        {"type": "ruby", "role": "center"},
        {"type": "diamond", "role": "side"},
    ])
    ambiguous = _from_rules("ruby diamond ring")
    _fill_from_llm(ambiguous, raw, "ruby diamond ring", has_image=False)
    assert [stone.role for stone in ambiguous.stones.value] == ["center"]

    explicit = _from_rules("ruby center stone with diamond side stones")
    _fill_from_llm(explicit, raw, "ruby center stone with diamond side stones", has_image=False)
    assert [(stone.type, stone.role) for stone in explicit.stones.value] == [
        ("ruby", "center"), ("diamond", "side")
    ]


def test_requesting_both_candidate_stones_is_not_priced_as_one_guessed_stone(ctx, db):
    st = start_case(ctx, "24k gold ring with ruby or diamond")
    st = customer_reply(ctx, st.case_id, "both")
    assert st.waiting == "jeweller" and st.escalation == "customer_multiple_stones_require_jeweller"
    assert db.query(QuoteRow).filter_by(case_id=st.case_id).count() == 0


def test_price_comparison_during_stone_choice_honours_the_budget_and_hands_off(ctx, db):
    st = start_case(ctx, "im looking for a 22k gold ring with some ruby or diamond in it")
    assert st.pending_fields == ["stone_type"]

    st = customer_reply(ctx, st.case_id, "whats the price difference will be? my budget i can make upto 10k")

    assert st.waiting == "jeweller"
    assert st.escalation == "customer_stone_price_comparison_requires_jeweller"
    assert st.pending_fields == []
    assert st.spec.budget_aed.value == D("10000")
    assert st.spec.budget_aed.present
    assert db.query(QuoteRow).filter_by(case_id=st.case_id).count() == 0
    response = db.query(Outbox).filter_by(case_id=st.case_id).order_by(Outbox.id).all()[-1].body
    assert "10,000" in response and "ruby" in response and "diamond" in response
    assert "compare" in response.lower() and "jeweller" in response.lower()
    assert "Which would you like as the centre stone?" not in response


def test_two_individual_ring_sizes_in_a_short_reply_are_read_back_before_handover(ctx, db):
    st = start_case(ctx, "i need a pair of gold diamond ring to be made for my wedding")
    if "karat" in st.pending_fields:
        st = customer_reply(ctx, st.case_id, "22 works")
    assert st.pending_fields == ["size"]

    st = customer_reply(ctx, st.case_id, "one is 6 another is 7")

    assert st.pending_fields == ["multi_order_confirm"]
    assert st.waiting == "customer"
    assert st.pending_multi_order is not None
    assert st.pending_multi_order.count == 2
    assert st.pending_multi_order.sizes == ["6", "7"]
    response = db.query(Outbox).filter_by(case_id=st.case_id).order_by(Outbox.id).all()[-1].body
    assert "2 rings" in response.lower() and "size 6" in response.lower() and "size 7" in response.lower()
    assert db.query(QuoteRow).filter_by(case_id=st.case_id).count() == 0


# ------------------------------------------------------------------ budget fitting (pure code)
def test_largest_standard_carat_within_budget_is_chosen_using_real_quotes(book, rates, now):
    base, idx = stone_request_for_fit(
        [type("S", (), dict(type="diamond", quality=None, count=1, carat_each=None, role="center"))()], 18, "ring")
    sug = suggest_centre_carat(base, idx, book, rates, now, D("3500"), vat_rate=D("0.05"))
    # 18K ring 4-6g: metal 900-1350 + making 150-180; diamond 6000/ct generic. Largest 'high' total within 3,500:
    assert sug is not None and sug.quote.total_high <= D("3500")
    bigger = [c for c in (D("0.25"), D("0.30"), D("0.40")) if c > sug.carat]
    assert bigger, "there is a larger standard size, so the suggestion is the largest that fits"
    base2 = base.model_copy(update={"stones": [StoneRequest(type="diamond", count=1, carat_each=bigger[0])]})
    from app.pricing.engine import price
    assert price(base2, book, rates, now, vat_rate=D("0.05")).total_high > D("3500")


def test_no_suggestion_when_even_the_smallest_size_is_over_budget(book, rates, now):
    base, idx = stone_request_for_fit(
        [type("S", (), dict(type="diamond", quality=None, count=1, carat_each=None, role="center"))()], 18, "ring")
    assert suggest_centre_carat(base, idx, book, rates, now, D("500"), vat_rate=D("0.05")) is None


# ------------------------------------------------------------------ the conversation, scripted
def scripted(ctx, understanding):
    """An LLM that understands messages (JSON per call, in order) and rewrites drafts by echoing them with a greeting."""
    replies = list(understanding)

    def fn(system, user):
        if '"draft"' in user:
            d = json.loads(user)
            return json.dumps({"text": "Certainly. " + d["draft"]})
        return replies.pop(0) if replies else "{}"
    ctx.llm = FakeLLM(fn)
    return ctx


def test_budget_conversation_end_to_end_with_a_suggestion_and_a_yes(ctx, db):
    ctx.settings = ctx.settings.model_copy(update={"llm_talk": True})
    scripted(ctx, [
        json.dumps({"piece_type": "ring", "colour": "rose", "stones": [{"type": "diamond", "role": "center"}],
                    "budget_aed": 5000, "centre_stone_change": "smaller"}),
        json.dumps({"karat": 18}), json.dumps({"accepts_suggestion": True}),
    ])
    st = start_case(ctx, SENTENCE)
    assert st.pending_fields == ["karat"]  # one field per message; not the stone size yet: it needs the karat first
    first = strip_greeting(db.query(Outbox).filter_by(kind="question").one().body)
    assert first.startswith("Certainly.") and "karat" in first.lower() and "ring size" not in first.lower()

    st = customer_reply(ctx, st.case_id, "18K, ring size 12")
    assert st.pending_fields == ["stone_type"] and "stone_type" in st.confirming  # the model's "diamond" is only a guess
    st = customer_reply(ctx, st.case_id, "yes")
    assert st.pending_fields == ["stone_carat"] and st.suggestion
    assert D(st.suggestion["total_high"]) <= D("5000")  # an engine quote that fits the budget
    msg = db.query(Outbox).filter_by(kind="question").order_by(Outbox.id).all()[-1].body
    assert "5,000" in msg and st.suggestion["carat"].rstrip("0").rstrip(".") in msg.replace("0.30", "0.3")
    assert [q["label"] for q in quick_replies(st.pending_fields, st.suggestion, "en")][0] == "Yes, that size"

    suggested = D(st.suggestion["carat"])
    st = customer_reply(ctx, st.case_id, "yes")
    assert st.waiting == "jeweller" and st.quote_status == "pending_approval"
    centre = st.spec.stones.value[0]
    assert centre.carat_each == suggested and centre.p("carat").source == "customer_answer"  # the carat only


def test_yes_is_understood_without_the_llm_too(ctx, db):
    st = start_case(ctx, "18K rose gold ring size 12 with a diamond, centre stone smaller, budget around AED 5,000")
    assert st.suggestion and st.pending_fields == ["stone_carat"]
    st = customer_reply(ctx, st.case_id, "sounds good")
    assert st.waiting == "jeweller"
    row = db.query(AuditLog).filter_by(case_id=st.case_id, tool="extract_spec").all()[-1]
    assert row.reason == "accepted the suggested size"


def test_cost_question_gets_an_engine_based_budget_answer_without_exposing_a_quote(ctx, db):
    ctx.settings.confirm_before_quote_enabled = True
    def llm_reply(system, user):
        if '"draft"' in user:
            return json.dumps({"text": json.loads(user)["draft"]})
        if "what would this ring cost?" in user:
            return json.dumps({"message_intent": "question", "question_topic": "price"})
        return "{}"
    ctx.llm = FakeLLM(llm_reply)
    st = start_case(ctx, "custom 18K rose gold ring size 7 with a 0.3 carat diamond, budget AED 4000")
    assert st.pending_fields == ["confirm"]

    st = customer_reply(ctx, st.case_id, "what would this ring cost?")

    assert st.pending_fields == ["confirm"] and st.waiting == "customer"
    messages = [m.body for m in db.query(Outbox).filter_by(case_id=st.case_id).order_by(Outbox.id)]
    response = messages[-1]
    assert "current estimate" in response.lower() and "budget" in response.lower()
    assert not any(c.isdigit() for c in response)
    assert db.query(QuoteRow).filter_by(case_id=st.case_id).count() == 0


@pytest.mark.parametrize("question", ("what is the price for each karat?", "what is the price of each karat?"))
def test_each_karat_rate_question_answers_from_recorded_rates_without_selecting_a_karat(ctx, db, question):
    st = start_case(ctx, "gold ring")
    assert st.pending_fields == ["karat"]

    st = customer_reply(ctx, st.case_id, question)

    response = db.query(Outbox).filter_by(case_id=st.case_id, kind="status").one()
    assert all(value in response.body for value in ("18K: AED 225.00", "24K: AED 300.00", "per gram"))
    assert "rates may change" in response.body
    assert st.pending_fields == ["karat"] and not st.spec.karat.present
    assert db.query(NumberCheckLog).filter_by(target_ref=st.case_id, ok=True).count() == 1


def test_market_price_for_each_during_karat_question_uses_contextual_karat_rates(ctx, db):
    st = start_case(ctx, "i need a gold ruby ring to be made for my wedding")
    assert st.pending_fields == ["karat"]

    st = customer_reply(ctx, st.case_id, "what is todays market price for each?")

    response = db.query(Outbox).filter_by(case_id=st.case_id, kind="status").one()
    assert all(value in response.body for value in (
        "18K: AED 225.00", "22K: AED 275.00", "24K: AED 300.00", "per gram"
    ))
    assert "not finished jewellery prices" in response.body
    assert st.pending_fields == ["karat"] and not st.spec.karat.present
    assert db.query(QuoteRow).filter_by(case_id=st.case_id).count() == 0


def test_karat_price_comparison_during_karat_question_does_not_show_stock(ctx, db):
    st = start_case(ctx, "i need a pair of gold diamond ring to be made for my wedding")
    assert st.pending_fields == ["karat"]

    st = customer_reply(ctx, st.case_id, "i prefer 24, but i like to see all price and compare")

    response = db.query(Outbox).filter_by(case_id=st.case_id, kind="status").one()
    assert "18K: AED 225.00" in response.body and "24K: AED 300.00" in response.body
    assert "per gram" in response.body
    assert st.spec.karat.value == 24
    assert db.query(Outbox).filter_by(case_id=st.case_id, kind="stock_options").count() == 0
    assert db.query(QuoteRow).filter_by(case_id=st.case_id).count() == 0


def test_price_difference_between_two_karats_is_answered_without_selecting_one(ctx, db):
    st = start_case(ctx, "i need a gold ring to be made for my wedding")
    assert st.pending_fields == ["karat"]

    st = customer_reply(ctx, st.case_id, "um whats the price difference between 24 and 22k?")

    response = db.query(Outbox).filter_by(case_id=st.case_id, kind="status").one()
    body = response.body.lower()
    assert all(value in body for value in (
        "22k: aed 275.00", "24k: aed 300.00", "difference: aed 25.00", "per gram"
    ))
    assert st.pending_fields == ["karat"] and not st.spec.karat.present
    assert db.query(QuoteRow).filter_by(case_id=st.case_id).count() == 0
    assert not any(
        "Just to be sure, is it 22K gold?" in message.body
        for message in db.query(Outbox).filter_by(case_id=st.case_id).all()
    )


def test_specific_karat_rate_question_does_not_turn_into_a_piece_price_or_selection(ctx, db):
    st = start_case(ctx, "gold ring")

    st = customer_reply(ctx, st.case_id, "what is the 18K gold rate per gram?")

    response = db.query(Outbox).filter_by(case_id=st.case_id, kind="status").one()
    assert "18K: AED 225.00" in response.body
    assert "24K: AED 300.00" not in response.body
    assert st.pending_fields == ["karat"] and not st.spec.karat.present


@pytest.mark.parametrize(
    "initial, question, expected_pending",
    [
        ("I want a 22K gold ring", "what's the price for 22K?", None),
        ("custom 22K white gold ring size 7 with a diamond", "no, what's the price for 22K?", "budget_aed"),
    ],
)
def test_single_karat_price_question_uses_market_rate_even_when_llm_says_price(
    ctx, db, initial, question, expected_pending,
):
    st = start_case(ctx, initial)
    if expected_pending:
        assert st.pending_fields == ["stone_carat"]
        st = customer_reply(ctx, st.case_id, "0.3 carat")
        assert st.pending_fields == [expected_pending]

    ctx.settings = ctx.settings.model_copy(update={
        "llm_provider": "groq", "planner_use_llm": False, "llm_talk": False,
    })
    ctx.llm = FakeLLM([json.dumps({
        "message_intent": "question",
        "contains_question": True,
        "question_topic": "price",
    })])
    st = customer_reply(ctx, st.case_id, question)

    response = db.query(Outbox).filter_by(case_id=st.case_id, kind="status").order_by(Outbox.id.desc()).first()
    assert "22K: AED 275.00" in response.body
    assert "per gram" in response.body
    assert "final quote" not in response.body
    if expected_pending:
        assert st.pending_fields == [expected_pending]
    assert db.query(QuoteRow).filter_by(case_id=st.case_id).count() == 0


def test_karat_preference_and_market_rate_question_are_both_handled_before_next_field(ctx, db):
    st = start_case(ctx, "gold ring size 7")
    assert st.pending_fields == ["karat"]

    ctx.settings = ctx.settings.model_copy(update={
        "llm_provider": "groq", "planner_use_llm": False, "llm_talk": False,
    })
    ctx.llm = FakeLLM([json.dumps({
        "message_intent": "question",
        "contains_question": True,
        "question_topic": "price",
        "requested_karats": [22],
        "karat": 22,
        "selected_karat": 22,
    })])
    st = customer_reply(ctx, st.case_id, "i prefer 22k, whats the price for it?")

    response = db.query(Outbox).filter_by(case_id=st.case_id, kind="status").order_by(Outbox.id.desc()).first()
    assert "22K: AED 275.00" in response.body and "per gram" in response.body
    assert st.spec.karat.present and st.spec.karat.value == 22
    assert st.pending_fields != ["karat"]
    assert db.query(QuoteRow).filter_by(case_id=st.case_id).count() == 0


def test_repeated_single_karat_rate_question_is_answered_differently(ctx, db):
    st = start_case(ctx, "I want a gold ring.")
    st = customer_reply(ctx, st.case_id, "what's the price for 22K?")
    first_rate = db.query(Outbox).filter_by(case_id=st.case_id, kind="status").order_by(Outbox.id.desc()).first()
    assert first_rate is not None and "22K: AED 275.00" in first_rate.body

    customer_reply(ctx, st.case_id, "no, what's the price for 22K?")
    second_rate = db.query(Outbox).filter_by(case_id=st.case_id, kind="status").order_by(Outbox.id.desc()).first()

    assert second_rate is not None
    assert second_rate.body != first_rate.body
    assert "22K: AED 275.00" in second_rate.body
    assert "asked again" in second_rate.body.lower()


def test_question_about_available_designs_keeps_the_requested_piece_type():
    llm = FakeLLM([json.dumps({
        "message_intent": "question",
        "contains_question": True,
        "question_topic": "options",
        "piece_type": "ring",
        "stock_browse": True,
    })])
    result = extract("What designs do you have for engagement rings?", llm=llm, settings=S)

    assert result.spec.piece_type.present and result.spec.piece_type.value == "ring"


def test_foreign_currency_budget_requires_an_aed_amount_before_continuing(ctx, db):
    st = start_case(ctx, "My budget is about $1500")

    assert st.foreign_budget_currency_pending
    assert st.pending_fields == ["budget_currency"]
    assert not st.spec.budget_aed.present
    question = db.query(Outbox).filter_by(case_id=st.case_id, kind="question").order_by(Outbox.id.desc()).first()
    assert question is not None and "AED" in question.body

    st = customer_reply(ctx, st.case_id, "5500")

    assert not st.foreign_budget_currency_pending
    assert st.spec.budget_aed.value == D("5500")


def test_basically_pure_karat_answer_maps_to_24k():
    assert parse_answer("karat", "22, that one, the one that's basically pure") == 24


def test_known_stone_component_close_to_budget_is_flagged_before_full_spec_is_known(ctx, db):
    st = start_case(ctx, "My budget is AED 6000")
    st = customer_reply(ctx, st.case_id, "a 1 carat diamond")

    warnings = db.query(Outbox).filter_by(case_id=st.case_id).all()
    assert any("stone component is already close to your budget" in item.body.lower() for item in warnings)
    assert st.spec.is_missing("karat")


def test_repeated_unanswered_piece_price_question_clarifies_instead_of_looping(ctx, db):
    def llm_reply(system, user):
        if "what would this ring cost?" in user.lower():
            return json.dumps({"message_intent": "question", "question_topic": "price"})
        return "{}"

    ctx.settings = ctx.settings.model_copy(update={
        "llm_provider": "groq", "planner_use_llm": False, "llm_talk": False,
    })
    ctx.llm = FakeLLM(llm_reply)
    st = start_case(ctx, "custom 18K gold ring")

    st = customer_reply(ctx, st.case_id, "what would this ring cost?")
    first = db.query(Outbox).filter_by(case_id=st.case_id, kind="status").order_by(Outbox.id.desc()).first()
    assert "checked by the jeweller" in first.body.lower()

    st = customer_reply(ctx, st.case_id, "what would this ring cost?")
    second = db.query(Outbox).filter_by(case_id=st.case_id, kind="status").order_by(Outbox.id.desc()).first()
    assert second.body != first.body
    assert "gold rate per gram" in second.body.lower()
    assert "final price of this specific piece" in second.body.lower()


def test_repeated_pending_question_is_rephrased_once_then_handed_off(ctx, db):
    st = start_case(ctx, "gold ring")
    first = db.query(Outbox).filter_by(case_id=st.case_id, kind="question").order_by(Outbox.id.desc()).first()
    assert st.pending_fields == ["karat"]

    st = customer_reply(ctx, st.case_id, "I am still deciding, and my budget is AED 7000")
    second = db.query(Outbox).filter_by(case_id=st.case_id, kind="question").order_by(Outbox.id.desc()).first()
    assert second.body != first.body
    assert "gold purity" in second.body.lower()
    assert st.pending_fields == ["karat"] and not st.escalation

    st = customer_reply(ctx, st.case_id, "I am still deciding")
    handoff = db.query(Outbox).filter_by(case_id=st.case_id, kind="help").order_by(Outbox.id.desc()).first()
    assert handoff is not None and "jeweller" in handoff.body.lower()
    assert st.escalation == "customer_repeated_question_loop_guard"


def test_price_question_with_karat_suffix_on_only_the_last_value_returns_both_rates(ctx, db):
    st = start_case(ctx, "gold ring")

    st = customer_reply(ctx, st.case_id, "what is todays market price for 24 and 22k?")

    response = db.query(Outbox).filter_by(case_id=st.case_id, kind="status").one()
    assert "24K: AED 300.00" in response.body
    assert "22K: AED 275.00" in response.body
    assert "18K:" not in response.body
    assert st.pending_fields == ["karat"] and not st.spec.karat.present


def test_rates_for_multiple_karats_are_answered_while_a_different_field_is_pending(ctx, db):
    st = start_case(ctx, "22K gold ring")
    assert "karat" not in st.pending_fields and st.spec.karat.value == 22

    st = customer_reply(ctx, st.case_id, "what is today's price for 24 and 22?")

    response = db.query(Outbox).filter_by(case_id=st.case_id, kind="status").order_by(Outbox.id.desc()).first()
    assert "22K: AED 275.00" in response.body and "24K: AED 300.00" in response.body
    assert st.spec.karat.value == 22
    assert st.pending_fields != ["karat"]


def test_all_karat_rates_are_answered_after_the_karat_field_is_already_set(ctx, db):
    st = start_case(ctx, "22K gold ring")

    st = customer_reply(ctx, st.case_id, "what is the price for all?")

    response = db.query(Outbox).filter_by(case_id=st.case_id, kind="status").order_by(Outbox.id.desc()).first()
    assert all(f"{karat}K:" in response.body for karat in (9, 14, 18, 21, 22, 24))
    assert st.spec.karat.value == 22


def test_initial_gold_rate_question_for_all_karats_is_answered(ctx, db):
    st = start_case(ctx, "What is today's gold price for all karats?")

    response = db.query(Outbox).filter_by(case_id=st.case_id, kind="status").one()
    assert all(f"{karat}K:" in response.body for karat in (9, 14, 18, 21, 22, 24))
    assert "per gram" in response.body


def test_two_karats_without_a_rate_request_are_clarified_not_assumed_to_be_both(ctx, db):
    st = start_case(ctx, "gold ring")
    st = customer_reply(ctx, st.case_id, "22K and 24K")

    question = db.query(Outbox).filter_by(case_id=st.case_id, kind="question").order_by(Outbox.id.desc()).first()
    assert st.pending_fields == ["karat"]
    assert st.spec.karat_candidates == [22, 24] and not st.spec.karat_options
    assert "22K" in question.body and "24K" in question.body
    assert "two separate pieces" in question.body.lower()


def test_missing_requested_karat_rate_is_reported_instead_of_silently_omitted(ctx, db):
    from app.db.models import GoldRateLog

    db.query(GoldRateLog).filter_by(karat=22).delete()
    db.flush()
    st = start_case(ctx, "gold ring")

    st = customer_reply(ctx, st.case_id, "what is the price for 22K and 24K?")

    response = db.query(Outbox).filter_by(case_id=st.case_id, kind="status").one()
    assert "24K: AED 300.00" in response.body
    assert "22K" in response.body and "no recorded rate available" in response.body.lower()


def test_contextual_rate_question_is_classified_before_a_pending_karat_can_capture_query_numbers(ctx, db):
    st = start_case(ctx, "gold ring")
    first_question = db.query(Outbox).filter_by(case_id=st.case_id, kind="question").order_by(Outbox.id).first()
    db.add(Inbox(case_id=st.case_id, body="My number is +971 50 123 4567 and email is customer@example.com.",
                 image_path=None, language="en", ts=ctx.now()))
    db.flush()
    ctx.settings = ctx.settings.model_copy(update={"llm_provider": "groq", "planner_use_llm": False})
    ctx.llm = FakeLLM([json.dumps({
        "message_intent": "question",
        "question_topic": "gold_rates",
        "requested_karats": [24, 22],
        "karat": 22,
    })])

    st = customer_reply(ctx, st.case_id, "I'm not sure. What is today's price for 24K and 22K?")

    response = db.query(Outbox).filter_by(case_id=st.case_id, kind="status").one()
    assert "24K: AED 300.00" in response.body and "22K: AED 275.00" in response.body
    assert "18K:" not in response.body
    assert st.pending_fields == ["karat"] and not st.spec.karat.present
    assert not st.spec.karat_candidates and not st.spec.karat_options
    assert first_question.body in ctx.llm.calls[0]["user"]
    assert '"speaker": "assistant"' in ctx.llm.calls[0]["user"]
    assert "[removed]" in ctx.llm.calls[0]["user"]
    assert "+971 50 123 4567" not in ctx.llm.calls[0]["user"]
    assert "customer@example.com" not in ctx.llm.calls[0]["user"]


@pytest.mark.parametrize("text,requested,all_rates", [
    ("Could you give me the going gram figure for eighteen carat?", [18], False),
    ("How are twenty-two and twenty-four karat standing today?", [22, 24], False),
    ("Put the market values for 14K and 21K side by side for me.", [14, 21], False),
    ("What would the metal portion run per gram at 9, 18, and 22 carat?", [9, 18, 22], False),
    ("Lay out the current gram values across every gold purity you carry.", [], True),
])
def test_rate_paraphrases_are_routed_by_semantic_classification(ctx, db, text, requested, all_rates):
    st = start_case(ctx, "gold ring")
    ctx.settings = ctx.settings.model_copy(update={
        "llm_provider": "groq", "planner_use_llm": False, "llm_talk": False,
    })
    ctx.llm = FakeLLM([json.dumps({
        "message_intent": "question",
        "contains_question": True,
        "question_topic": "gold_rates",
        "requested_karats": requested,
        "requested_all_karats": all_rates,
    })])

    st = customer_reply(ctx, st.case_id, text)

    response = db.query(Outbox).filter_by(case_id=st.case_id, kind="status").order_by(Outbox.id.desc()).first()
    expected = [9, 14, 18, 21, 22, 24] if all_rates else requested
    assert response is not None
    assert all(f"{karat}K:" in response.body for karat in expected)
    if not all_rates:
        assert all(f"{karat}K:" not in response.body for karat in set([9, 14, 18, 21, 22, 24]) - set(expected))
    assert text in ctx.llm.calls[0]["user"]
    assert "Full conversation history" in ctx.llm.calls[0]["user"]


@pytest.mark.parametrize("text", [
    "That works for me; what does it come to per gram today?",
    "I am happy with that choice. What is the current gold rate?",
    "Go with the karat we discussed. What does it cost by weight?",
    "Fine by me; can you give me the going rate for that purity?",
    "I will take that karat. Where is the gram price sitting today?",
])
def test_confirmation_plus_rate_paraphrases_commit_and_answer(ctx, db, text):
    st = start_case(ctx, "gold ring")
    st = customer_reply(ctx, st.case_id, "maybe 18K")
    assert st.confirming == ["karat"] and st.pending_fields == ["karat"]
    ctx.settings = ctx.settings.model_copy(update={
        "llm_provider": "groq", "planner_use_llm": False, "llm_talk": False,
    })
    ctx.llm = FakeLLM([json.dumps({
        "message_intent": "question",
        "contains_question": True,
        "question_topic": "price",
        "confirmed_fields": ["karat"],
    })])

    st = customer_reply(ctx, st.case_id, text)

    response = db.query(Outbox).filter_by(case_id=st.case_id, kind="status").order_by(Outbox.id.desc()).first()
    assert response is not None and "18K: AED 225.00" in response.body
    assert st.spec.karat.present and st.spec.karat.value == 18
    assert "karat" not in st.pending_fields and "karat" not in st.confirming
    assert "karat=18" in ctx.llm.calls[0]["user"]


def test_rate_question_does_not_discard_an_unconfirmed_karat(ctx, db):
    st = start_case(ctx, "gold ring")
    st = customer_reply(ctx, st.case_id, "maybe 18K")
    ctx.settings = ctx.settings.model_copy(update={
        "llm_provider": "groq", "planner_use_llm": False, "llm_talk": False,
    })
    ctx.llm = FakeLLM([json.dumps({
        "message_intent": "question",
        "contains_question": True,
        "question_topic": "gold_rates",
        "requested_karats": [18],
        "confirmed_fields": [],
    })])

    st = customer_reply(ctx, st.case_id, "What is today's rate for 18K?")

    response = db.query(Outbox).filter_by(case_id=st.case_id, kind="status").order_by(Outbox.id.desc()).first()
    assert response is not None and "18K: AED 225.00" in response.body
    assert st.spec.karat.hedged
    assert "karat" in st.pending_fields and "karat" in st.confirming


def test_semantic_rate_label_does_not_override_a_tentative_karat_question(ctx, db):
    st = start_case(ctx, "gold ring")
    ctx.settings = ctx.settings.model_copy(update={
        "llm_provider": "groq", "planner_use_llm": False, "llm_talk": False,
    })
    ctx.llm = FakeLLM([json.dumps({
        "message_intent": "question",
        "contains_question": True,
        "question_topic": "gold_rates",
        "requested_karats": [21],
        "karat": 21,
    })])

    st = customer_reply(ctx, st.case_id, "maybe 21K? not totally sure")

    messages = db.query(Outbox).filter_by(case_id=st.case_id).all()
    assert not any("21K: AED" in message.body for message in messages), [
        (message.kind, message.body) for message in messages
    ]
    assert st.spec.karat.value == 21, {
        "state": st.model_dump(mode="json"),
        "llm_calls": ctx.llm.calls,
        "messages": [(message.kind, message.body) for message in messages],
    }
    assert st.spec.karat.hedged and st.spec.karat.confidence <= 0.5


def test_arabic_multi_karat_rate_question_returns_all_requested_rates(ctx, db):
    ctx.settings = ctx.settings.model_copy(update={
        "llm_provider": "groq", "planner_use_llm": False, "llm_talk": False,
    })
    ctx.llm = FakeLLM([json.dumps({
        "message_intent": "question",
        "contains_question": True,
        "question_topic": "gold_rates",
        "requested_karats": [24, 21, 18],
    })])

    st = start_case(ctx, "ما هو سعر عيار 24 و21 و18؟", language="ar")

    assert set(st.last_answered_karats) == {18, 21, 24}
    response = db.query(Outbox).filter_by(case_id=st.case_id, kind="status").order_by(Outbox.id.desc()).first()
    assert response is not None
    assert "AED" in response.body and "K:" in response.body


def test_hedged_question_keeps_a_new_stone_and_applies_its_hedge():
    result = extract(
        "oh and maybe a sapphire too? not sure if that works with the design",
        llm=FakeLLM([json.dumps({
            "message_intent": "question",
            "contains_question": True,
            "question_topic": "other",
            "stones": [{"type": "sapphire", "count": 1, "role": "center"}],
        })]),
        settings=S,
    )

    centre = result.spec.centre_stone()
    assert centre is not None and centre.type == "sapphire"
    assert centre.p("type").hedged and centre.p("type").confidence <= 0.5


@pytest.mark.parametrize(
    "text,field,value,confidence,hedged",
    [
        ("I'm leaning towards 18k I think", "karat", 18, 0.7, False),
        ("I think white gold looks better with my skin tone than yellow does", "colour", "white", 0.9, False),
    ],
)
def test_soft_preferences_keep_their_confidence_shape(text, field, value, confidence, hedged):
    result = extract(text, llm=None, settings=S)
    attribute = getattr(result.spec, field)
    assert attribute.value == value
    assert attribute.confidence == confidence
    assert attribute.hedged is hedged


@pytest.mark.parametrize("text", [
    "For the pair, mine needs size 6 and theirs size 7.",
    "Could you size one band at 6 and its mate at 7?",
    "The matching rings need different fits: six for one, seven for the other.",
    "My partner wears a 7 and I use a 6; we need the same design.",
    "Please make a pair with one ring in size 6 and the other in size 7.",
])
def test_multiple_size_paraphrases_are_preserved_for_clarification(ctx, db, text):
    st = start_case(ctx, "18K rose gold ring")
    assert st.pending_fields == ["size"]
    ctx.settings = ctx.settings.model_copy(update={"llm_provider": "groq", "planner_use_llm": False})
    ctx.llm = FakeLLM([json.dumps({
        "message_intent": "answer",
        "multiple_values": [{
            "field": "size",
            "values": ["6", "7"],
            "relation": "separate_items",
        }],
    })])

    st = customer_reply(ctx, st.case_id, text)

    question = db.query(Outbox).filter_by(case_id=st.case_id, kind="question").order_by(Outbox.id.desc()).first()
    assert question is not None and "size 6" in question.body and "size 7" in question.body
    assert st.pending_multi_order is not None and st.pending_multi_order.sizes == ["6", "7"]
    assert "multiple_values" in ctx.llm.calls[0]["system"]
    assert text in ctx.llm.calls[0]["user"]


def test_ambiguous_multiple_sizes_are_acknowledged_and_clarified(ctx, db):
    st = start_case(ctx, "18K rose gold ring")
    ctx.settings = ctx.settings.model_copy(update={"llm_provider": "groq", "planner_use_llm": False})
    ctx.llm = FakeLLM([json.dumps({
        "message_intent": "answer",
        "multiple_values": [{
            "field": "size",
            "values": ["6", "7"],
            "relation": "unclear",
        }],
    })])

    st = customer_reply(ctx, st.case_id, "It could be a 6 or a 7; I am not sure which.")

    question = db.query(Outbox).filter_by(case_id=st.case_id, kind="question").order_by(Outbox.id.desc()).first()
    assert question is not None and "which size should i use" in question.body.lower()
    assert st.pending_fields == ["size"] and not st.spec.size.present


@pytest.mark.parametrize("relation", ["alternatives", "unclear", "separate_items"])
@pytest.mark.parametrize(("values", "text", "expected"), [
    (["9", "60"], "My ring size is US 9 (EU 60)", "9"),
    (["11", "65"], "My ring size is US 11 (EU 65)", "11"),
])
def test_equivalent_us_and_eu_ring_sizes_are_committed_as_one_value(ctx, db, relation, values, text, expected):
    st = start_case(ctx, "18K rose gold ring")
    assert st.pending_fields == ["size"]
    ctx.settings = ctx.settings.model_copy(update={"llm_provider": "groq", "planner_use_llm": False})
    ctx.llm = FakeLLM([json.dumps({
        "message_intent": "answer",
        "multiple_values": [{
            "field": "size",
            "values": values,
            "relation": relation,
        }],
    })])

    st = customer_reply(ctx, st.case_id, text)

    assert st.spec.size.value.number == D(expected)
    assert "size" not in st.pending_fields
    questions = db.query(Outbox).filter_by(case_id=st.case_id, kind="question").all()
    assert not any("different sizes for the same ring" in question.body.lower() for question in questions)


def test_equivalent_size_correction_after_an_ambiguous_pair_uses_the_current_turn(ctx, db):
    st = start_case(ctx, "18K rose gold ring")
    ctx.settings = ctx.settings.model_copy(update={"llm_provider": "groq", "planner_use_llm": False})
    ctx.llm = FakeLLM([json.dumps({
        "message_intent": "answer",
        "multiple_values": [{
            "field": "size",
            "values": ["9", "62"],
            "relation": "alternatives",
        }],
    })])

    st = customer_reply(ctx, st.case_id, "My ring size is US 9 (EU 62)")
    assert st.pending_fields == ["size"] and not st.spec.size.present

    ctx.llm = FakeLLM([json.dumps({
        "message_intent": "answer",
        "multiple_values": [{
            "field": "size",
            "values": ["9", "62", "9", "60"],
            "relation": "separate_items",
        }],
    })])
    st = customer_reply(ctx, st.case_id, "My ring size is US 9 (EU 60)")

    assert st.spec.size.value.number == D("9")
    assert "size" not in st.pending_fields
    questions = db.query(Outbox).filter_by(case_id=st.case_id, kind="question").all()
    assert sum("which size should i use" in question.body.lower() for question in questions) == 1


def test_different_us_and_eu_ring_sizes_still_require_clarification(ctx, db):
    st = start_case(ctx, "18K rose gold ring")
    ctx.settings = ctx.settings.model_copy(update={"llm_provider": "groq", "planner_use_llm": False})
    ctx.llm = FakeLLM([json.dumps({
        "message_intent": "answer",
        "multiple_values": [{
            "field": "size",
            "values": ["9", "62"],
            "relation": "alternatives",
        }],
    })])

    st = customer_reply(ctx, st.case_id, "US 9 (EU 62)")

    assert st.pending_fields == ["size"] and not st.spec.size.present
    question = db.query(Outbox).filter_by(case_id=st.case_id, kind="question").order_by(Outbox.id.desc()).first()
    assert question is not None and "which size should i use" in question.body.lower()


def test_approximate_centre_carat_range_is_kept_as_one_hedged_value(ctx, db):
    ctx.settings = ctx.settings.model_copy(update={"llm_provider": "groq", "planner_use_llm": False})
    ctx.llm = FakeLLM([json.dumps({
        "piece_type": "ring",
        "stones": [{"type": "diamond", "count": 1, "carat_each": "1.1", "role": "center"}],
        "multiple_values": [{
            "field": "stone_carat",
            "values": ["1", "1.1"],
            "relation": "alternatives",
        }],
    })])

    st = start_case(ctx, "The diamond should be about 1 carat, maybe 1.1.")

    centre = st.spec.centre_stone()
    assert centre is not None and centre.carat_each == D("1")
    assert centre.p("carat").hedged and centre.p("carat").confidence == 0.5
    assert st.spec.carat_deferred
    assert st.spec.carat_candidates == []
    assert st.spec.carat_range == [D("1"), D("1.1")]
    questions = db.query(Outbox).filter_by(case_id=st.case_id, kind="question").all()
    assert not any(
        phrase in question.body.lower()
        for question in questions
        for phrase in ("more than one value", "just to be sure", "which value")
    )
    statuses = db.query(Outbox).filter_by(case_id=st.case_id, kind="status").all()
    assert any("1–1.1 carats" in message.body for message in statuses)


def test_hypothetical_second_colour_is_retained_as_a_soft_preference(ctx):
    ctx.settings = ctx.settings.model_copy(update={"llm_provider": "groq", "planner_use_llm": False})
    ctx.llm = FakeLLM([json.dumps({"colour": "white"})])

    state = start_case(ctx, "I like white gold, though rose gold also looks nice in general")

    assert state.spec.colour.value == "white"
    assert state.spec.soft_colour_preferences == ["rose"]


@pytest.mark.parametrize("text", [
    "I'm weighing eighteen against twenty-two carat for this design.",
    "The piece could be 18K or 22K; I have not chosen between them.",
    "I am considering either 18 or 22 carat, not settled yet.",
    "Would you help me choose between eighteen-carat and twenty-two-carat gold?",
    "At this point both 18K and 22K are possibilities for my ring.",
])
def test_multiple_karat_paraphrases_are_not_silently_treated_as_a_choice(ctx, db, text):
    st = start_case(ctx, "gold ring")
    ctx.settings = ctx.settings.model_copy(update={"llm_provider": "groq", "planner_use_llm": False})
    ctx.llm = FakeLLM([json.dumps({
        "message_intent": "answer",
        "multiple_values": [{
            "field": "karat",
            "values": ["18", "22"],
            "relation": "alternatives",
        }],
    })])

    st = customer_reply(ctx, st.case_id, text)

    question = db.query(Outbox).filter_by(case_id=st.case_id, kind="question").order_by(Outbox.id.desc()).first()
    assert question is not None and "18K" in question.body and "22K" in question.body
    assert not st.spec.karat.present
    assert st.spec.karat_candidates == [18, 22]


def test_contextual_karat_followups_and_yes_plus_price_questions_are_answered(ctx, db):
    st = start_case(ctx, "gold ring")
    initial_question = db.query(Outbox).filter_by(case_id=st.case_id, kind="question").order_by(Outbox.id).first()
    assert all(f"{karat}K" in initial_question.body for karat in (9, 14, 18, 21, 22, 24))
    ctx.settings = ctx.settings.model_copy(update={
        "llm_provider": "groq", "planner_use_llm": False, "llm_talk": False,
    })
    ctx.llm = FakeLLM([
        json.dumps({
            "message_intent": "question", "question_topic": "gold_rates",
            "requested_karats": [22, 24],
        }),
        json.dumps({
            "message_intent": "question", "contains_question": True, "question_topic": "gold_rates",
            "requested_karats": [21, 18],
        }),
        json.dumps({
            "message_intent": "question", "contains_question": True, "question_topic": "gold_rates",
            "requested_karats": [21, 18],
        }),
    ])

    st = customer_reply(ctx, st.case_id, "what's today's market price for 22K and 24K?")
    assert st.pending_fields == ["karat"] and not st.spec.karat.present
    followup = db.query(Outbox).filter_by(case_id=st.case_id, kind="question").order_by(Outbox.id.desc()).first()
    assert followup.body == "Once you've had a chance to review the rates, which karat would you prefer for your piece?"
    assert not any(f"{karat}K" in followup.body for karat in (9, 14, 18, 21, 22, 24))
    st = customer_reply(ctx, st.case_id, "oh, then how about 21K and 18K?")
    response = db.query(Outbox).filter_by(case_id=st.case_id, kind="status").order_by(Outbox.id.desc()).first()
    assert "21K: AED 262.50" in response.body and "18K: AED 225.00" in response.body
    assert st.pending_fields == ["karat"] and not st.spec.karat.present

    st = customer_reply(ctx, st.case_id, "yes, what's the price?")
    response = db.query(Outbox).filter_by(case_id=st.case_id, kind="status").order_by(Outbox.id.desc()).first()
    assert "21K: AED 262.50" in response.body and "18K: AED 225.00" in response.body
    assert st.pending_fields == ["karat"] and not st.spec.karat.present


def test_contextual_rate_followup_survives_without_an_available_llm(ctx, db):
    st = start_case(ctx, "gold ring")
    st = customer_reply(ctx, st.case_id, "what's today's market price for 22K and 24K?")
    assert st.last_answered_topic == "gold_rates"
    st.last_answered_topic = None
    st.last_answered_karats = []
    save_state(ctx, db.get(Case, st.case_id), st)
    st = customer_reply(ctx, st.case_id, "oh, then how about 21K and 18K?")

    response = db.query(Outbox).filter_by(case_id=st.case_id, kind="status").order_by(Outbox.id.desc()).first()
    assert "21K: AED 262.50" in response.body and "18K: AED 225.00" in response.body
    assert st.pending_fields == ["karat"] and not st.spec.karat.present


def test_all_karat_rates_are_answered_when_model_labels_the_question_as_general_price(ctx, db):
    st = start_case(ctx, "gold ring")
    assert st.pending_fields == ["karat"]
    ctx.settings = ctx.settings.model_copy(update={"llm_provider": "groq", "planner_use_llm": False})
    ctx.llm = FakeLLM([json.dumps({
        "message_intent": "question",
        "contains_question": True,
        "question_topic": "price",
        "requested_all_karats": True,
    })])

    st = customer_reply(ctx, st.case_id, "not sure, wants the price different for all?")

    response = db.query(Outbox).filter_by(case_id=st.case_id, kind="status").one()
    assert all(f"{karat}K:" in response.body for karat in (9, 14, 18, 21, 22, 24))
    assert "per gram" in response.body and "not finished jewellery prices" in response.body
    assert all(f"\n- {karat}K:" in response.body for karat in (9, 14, 18, 21, 22, 24))
    assert st.pending_fields == ["karat"] and not st.spec.karat.present


def test_all_karat_question_survives_model_returning_null_stones(ctx, db):
    st = start_case(ctx, "gold ring")
    assert st.pending_fields == ["karat"]
    ctx.settings = ctx.settings.model_copy(update={"llm_provider": "groq", "planner_use_llm": False})
    ctx.llm = FakeLLM([json.dumps({
        "message_intent": "question",
        "contains_question": True,
        "question_topic": "gold_rates",
        "requested_all_karats": True,
        "requested_karats": None,
        "stones": None,
    })])

    st = customer_reply(ctx, st.case_id, "whats the todays market price for all?")

    response = db.query(Outbox).filter_by(case_id=st.case_id, kind="status").one()
    assert all(f"{karat}K:" in response.body for karat in (9, 14, 18, 21, 22, 24))
    assert st.pending_fields == ["karat"] and not st.spec.karat.present
    extraction = db.query(AuditLog).filter_by(case_id=st.case_id, tool="extract_spec").order_by(AuditLog.id.desc()).first()
    assert extraction.output_json["method"] == "llm"
    assert extraction.output_json["question_topic"] == "gold_rates"
    assert not any("invalid_llm_output" in event for event in extraction.output_json["events"])


def test_yes_and_a_price_question_commit_the_confirmed_field_before_the_answer(ctx, db):
    st = start_case(ctx, "gold ring")
    st = customer_reply(ctx, st.case_id, "maybe 18K")
    assert st.confirming == ["karat"] and st.pending_fields == ["karat"]

    ctx.settings = ctx.settings.model_copy(update={"llm_provider": "groq", "planner_use_llm": False})
    ctx.llm = FakeLLM([json.dumps({
        "message_intent": "question",
        "contains_question": True,
        "question_topic": "gold_rates",
        "requested_karats": [18],
        "confirmed_fields": ["karat"],
    })])
    st = customer_reply(ctx, st.case_id, "yes, what's the price?")

    response = db.query(Outbox).filter_by(case_id=st.case_id, kind="status").order_by(Outbox.id.desc()).first()
    next_question = db.query(Outbox).filter_by(case_id=st.case_id, kind="question").order_by(Outbox.id.desc()).first()
    assert st.spec.karat.present and st.spec.karat.value == 18 and "karat" not in st.pending_fields
    assert "18K: AED 225.00" in response.body
    assert response.id < next_question.id


def test_stale_recorded_gold_rates_are_identified_as_stale(ctx, db):
    from datetime import datetime
    from app.pricing.repo import append_gold_rate

    append_gold_rate(db, 18, D("231.00"), effective_at=datetime(2026, 11, 15, 11, 0))
    ctx.now = lambda: datetime(2026, 11, 20, 12, 0)
    st = start_case(ctx, "gold ring")

    st = customer_reply(ctx, st.case_id, "what is the 18K gold rate?")

    response = db.query(Outbox).filter_by(case_id=st.case_id, kind="status").one()
    assert "may not be up to date" in response.body
    assert "18K: AED 231.00" in response.body


def test_seeded_demo_gold_rates_are_not_presented_as_live_market_data(ctx, db):
    from datetime import datetime
    from app.pricing.repo import append_gold_rate

    append_gold_rate(db, 18, D("231.00"), effective_at=datetime(2026, 11, 15, 11, 0),
                     note="sample rate, not real")
    st = start_case(ctx, "gold ring")

    st = customer_reply(ctx, st.case_id, "what is the 18K gold rate?")

    response = db.query(Outbox).filter_by(case_id=st.case_id, kind="status").one()
    assert "demo samples, not live market prices" in response.body
    assert "18K: AED 231.00" in response.body
    assert response.body.count("demo sample") == 1
    assert "\n- 18K: AED 231.00" in response.body


def test_direct_details_question_reads_back_only_confirmed_spec_values(ctx, db):
    ctx.settings.confirm_before_quote_enabled = True
    def llm_reply(system, user):
        if '"draft"' in user:
            return json.dumps({"text": json.loads(user)["draft"]})
        if "what details do you have so far?" in user:
            return json.dumps({"message_intent": "question", "question_topic": "details"})
        return "{}"
    ctx.llm = FakeLLM(llm_reply)
    st = start_case(ctx, "custom 18K rose gold ring size 7 with a 0.3 carat diamond")

    st = customer_reply(ctx, st.case_id, "what details do you have so far?")

    messages = [m.body for m in db.query(Outbox).filter_by(case_id=st.case_id).order_by(Outbox.id)]
    response = messages[-2]
    assert "18K" in response and "rose gold" in response and "ring" in response
    assert "0.3 carat" in response and "size 7" in response
    assert st.pending_fields == ["confirm"] and st.waiting == "customer"


def test_a_positive_reaction_is_acknowledged_without_counting_as_an_unclear_answer(ctx, db):
    def llm_reply(system, user):
        if '"draft"' in user:
            return json.dumps({"text": json.loads(user)["draft"]})
        if "I love it so far" in user:
            return json.dumps({"message_intent": "reaction", "message_sentiment": "positive"})
        return "{}"
    ctx.llm = FakeLLM(llm_reply)
    st = start_case(ctx, "18K gold ring")
    pending = st.pending_fields[:]

    st = customer_reply(ctx, st.case_id, "I love it so far")

    messages = [m.body for m in db.query(Outbox).filter_by(case_id=st.case_id).order_by(Outbox.id)]
    assert any("glad you like the direction" in body.lower() for body in messages)
    assert st.pending_fields == pending and st.unclear_streak == 0


def test_a_spec_change_that_exceeds_budget_is_flagged_before_quote_approval(ctx, db):
    ctx.settings.confirm_before_quote_enabled = True
    st = start_case(ctx, "custom 18K rose gold ring size 7 with a 0.3 carat diamond, budget AED 3500")
    assert st.pending_fields == ["confirm"]

    st = customer_reply(ctx, st.case_id, "make the diamond 1 carat")

    messages = [m.body for m in db.query(Outbox).filter_by(case_id=st.case_id).order_by(Outbox.id)]
    assert st.spec.centre_stone().carat_each == D("1")
    assert any("above your budget" in body.lower() for body in messages), messages
    assert st.pending_fields == ["confirm"] and st.waiting == "customer"
    assert db.query(QuoteRow).filter_by(case_id=st.case_id).count() == 0


def test_budget_fit_request_offers_a_priced_change_and_holds_until_customer_confirms(ctx, db):
    ctx.settings.confirm_before_quote_enabled = True

    def llm_reply(system, user):
        if '"draft"' in user:
            return json.dumps({"text": json.loads(user)["draft"]})
        if "but you said it exceeds my budget" in user.lower():
            return json.dumps({"message_intent": "question", "question_topic": "price"})
        return "{}"

    ctx.llm = FakeLLM(llm_reply)
    st = start_case(
        ctx,
        "custom 18K yellow gold ring size 7 with 1.5 carat center diamond, "
        "12 side diamonds, budget AED 4000",
    )
    assert st.pending_fields == ["side_stone_carat"]
    st = customer_reply(ctx, st.case_id, "0.01 carat each")
    assert st.pending_fields == ["confirm"]

    st = customer_reply(ctx, st.case_id, "we can adjust the design as per my budget and put it under 5k")

    assert st.budget_adjustment_pending and st.suggestion
    suggested_carat = D(st.suggestion["carat"])
    assert suggested_carat < D("1.5") and D(st.suggestion["total_high"]) <= D("5000")
    assert st.pending_fields == ["stone_carat"] and st.waiting == "customer"
    assert db.query(QuoteRow).filter_by(case_id=st.case_id).count() == 0
    proposal = db.query(Outbox).filter_by(case_id=st.case_id, kind="question").order_by(Outbox.id).all()[-1].body
    assert "largest standard size" in proposal.lower() and "estimated total" in proposal.lower()
    assert "unchanged" in proposal.lower()

    st = customer_reply(ctx, st.case_id, "but you said it exceeds my budget, right?")

    assert st.budget_adjustment_pending and st.suggestion
    assert st.pending_fields == ["stone_carat"] and st.waiting == "customer"
    messages = [m.body for m in db.query(Outbox).filter_by(case_id=st.case_id).order_by(Outbox.id)]
    assert any("current pricing estimate is above your budget" in m.lower() for m in messages)
    assert "before i prepare your quote" not in messages[-1].lower()
    assert "largest standard size" in messages[-1].lower()

    st = customer_reply(ctx, st.case_id, "no")
    assert st.budget_adjustment_pending and st.pending_fields == ["confirm_change"]
    assert "what would you like to adjust instead" in db.query(Outbox).filter_by(
        case_id=st.case_id, kind="question"
    ).order_by(Outbox.id).all()[-1].body.lower()
    assert db.query(QuoteRow).filter_by(case_id=st.case_id).count() == 0

    st = customer_reply(ctx, st.case_id, "make the centre diamond 0.3 carat")
    assert st.spec.centre_stone().carat_each == D("0.3")
    assert not st.budget_adjustment_pending
    assert st.pending_fields == ["confirm"] and st.waiting == "customer"
    assert db.query(QuoteRow).filter_by(case_id=st.case_id).count() == 0


def test_a_different_size_overrides_the_suggestion(ctx, db):
    st = start_case(ctx, "18K rose gold ring size 12 with a diamond, centre stone smaller, budget around AED 5,000")
    st = customer_reply(ctx, st.case_id, "no, 0.2 carat please")
    assert st.waiting == "jeweller"
    assert st.spec.stones.value[0].carat_each == D("0.2") and st.spec.stones.value[0].p("carat").confidence == 1.0


def test_the_model_cannot_put_a_number_in_front_of_the_customer(ctx, db):
    hostile = ctx
    hostile.llm = FakeLLM(lambda s, u: json.dumps({"text": "Great news, it is only AED 1! {budget} {total}"})
                          if '"draft"' in u else "{}")
    start_case(hostile, "18K gold ring with a diamond, centre stone smaller, budget around AED 5,000")
    for m in db.query(Outbox).all():
        assert "AED 1!" not in m.body and "{" not in m.body  # rejected, the template was sent instead


def test_wording_in_arabic_is_validated_the_same_way(ctx, db):
    ctx.settings = ctx.settings.model_copy(update={"llm_talk": True})
    ctx.llm = FakeLLM(lambda s, u: json.dumps({"text": "بالتأكيد. " + json.loads(u)["draft"]}) if '"draft"' in u else "{}")
    st = start_case(ctx, "خاتم ذهب عيار ١٨ وردي")
    body = strip_greeting(db.query(Outbox).filter_by(kind="question").one().body)
    assert body.startswith("بالتأكيد") and "مقاس" in body and st.language == "ar"


def test_quick_replies_for_each_kind_of_question():
    assert [q["value"] for q in quick_replies(["karat"], None, "en")] == ["24K", "22K", "21K", "18K", "14K", "9K"]
    assert {q["label"] for q in quick_replies(["colour"], None, "en")} == {"Yellow gold", "White gold", "Rose gold"}
    stone = quick_replies(["stone_carat"], {"carat": "0.30"}, "en")
    assert [q["label"] for q in stone] == ["Yes, that size", "Ask jeweller to recommend"]
    assert "Not sure, like my photo" not in [
        q["label"] for q in quick_replies(["stone_carat"], None, "en")
    ]
    assert [q["label"] for q in quick_replies(
        ["stone_carat"], None, "en", has_reference_photo=True
    )][-1] == "Not sure, like my photo"
    assert [q["label"] for q in quick_replies(
        ["stone_carat"], None, "ar", has_reference_photo=True
    )][-1] == "لست متأكداً، مثل صورتي"
    assert "لست متأكداً، مثل صورتي" not in [
        q["label"] for q in quick_replies(["stone_carat"], None, "ar")
    ]
    assert [c["label"] for c in quick_replies(["size"], None, "en")] == ["Help me find my size", "I'll decide later"]  # a size can be found, or left for the shop
    assert quick_replies(["karat"], None, "ar")[0]["value"] == "عيار 24"


def test_every_template_pair_still_has_matching_placeholders_and_no_digits():
    import string
    for name in T.TEMPLATES["en"]:
        f = lambda lang: {x for _, x, _, _ in string.Formatter().parse(T.TEMPLATES[lang][name]) if x}
        assert f("en") == f("ar"), name
        assert not T.template_has_digits(T.TEMPLATES["en"][name]) and not T.template_has_digits(T.TEMPLATES["ar"][name])
    assert is_affirmative("yes") and not is_affirmative("no thanks")


def test_the_wording_may_acknowledge_the_budget_with_its_currency_through_a_placeholder(ctx, db):
    ctx.settings = ctx.settings.model_copy(update={"llm_talk": True})
    seen = {}

    def fn(system, user):
        if '"draft"' in user:
            seen["prompt"] = json.loads(user)
            return json.dumps({"text": "Happy to keep it within {budget_text}. " + seen["prompt"]["draft"]})
        return "{}"
    ctx.llm = FakeLLM(fn)
    start_case(ctx, "gold ring, centre stone smaller, budget around AED 5,000")
    body = strip_greeting(db.query(Outbox).filter_by(kind="question").first().body)
    assert body.startswith("Happy to keep it within AED 5,000.")
    assert "budget_text" in seen["prompt"]["optional"]


def test_the_jeweller_sees_the_requested_stone_change_in_the_spec(ctx, db):
    from app.api.views import quote_detail
    from app.db.models import QuoteRow
    st = start_case(ctx, "18K rose gold ring size 12 with a 0.5 carat diamond, centre stone a bit smaller")
    rows = {r["field"]: r for r in quote_detail(ctx, db.get(QuoteRow, st.quote_id))["spec_rows"]}
    assert rows["centre_stone_change"]["value"] == "smaller"


def test_budget_is_saved_when_the_customer_is_unsure_about_karat(ctx, db):
    st = start_case(ctx, "ruby ring")
    assert st.pending_fields == ["karat"]

    st = customer_reply(ctx, st.case_id, "not sure, im looking under budegt 7000")

    assert st.spec.budget_aed.value == D("7000")
    assert st.spec.budget_scope == "total"


def test_budgeted_ruby_and_diamond_conversation_uses_context_after_ring_size(ctx, db):
    st = start_case(ctx, "gold ring with a ruby centre stone and two diamond side stones")
    assert st.pending_fields == ["karat"]

    st = customer_reply(ctx, st.case_id, "not sure, im looking under budegt 7000")
    assert st.spec.budget_aed.value == D("7000")

    st = customer_reply(ctx, st.case_id, "if 22k comes under my budget then yeah im okay with that")
    assert st.spec.karat.value == 22 and st.pending_fields == ["size"]

    st = customer_reply(ctx, st.case_id, "its 7")
    assert st.waiting == "jeweller"
    assert st.escalation == "budgeted_stone_sizes_require_jeweller"
    assert db.query(QuoteRow).filter_by(case_id=st.case_id).count() == 0
    messages = [m.body.lower() for m in db.query(Outbox).filter_by(case_id=st.case_id).order_by(Outbox.id)]
    assert any("budget of aed 7,000" in body and "jeweller" in body for body in messages)
    assert not any("common sizes are" in body or "what size would you like" in body for body in messages)


def test_single_ruby_budget_after_size_gets_a_priced_suggestion_not_a_generic_menu(ctx, db):
    st = start_case(ctx, "I'm looking for a ruby ring")
    assert st.pending_fields == ["karat"]

    st = customer_reply(ctx, st.case_id, "not sure, im looking under budget AED 7,000")
    assert st.spec.budget_aed.value == D("7000")

    st = customer_reply(ctx, st.case_id, "if 22k comes under my budget then yeah im okay with that")
    assert st.spec.karat.value == 22 and st.pending_fields == ["size"]
    st = customer_reply(ctx, st.case_id, "its 7")

    assert st.pending_fields == ["stone_carat"] and st.suggestion
    suggestion = D(st.suggestion["carat"])
    assert D(st.suggestion["total_high"]) <= D("7000")
    assert [reply["label"] for reply in quick_replies(["stone_carat"], st.suggestion, "en")] == [
        "Yes, that size", "Ask jeweller to recommend"
    ]
    message = db.query(Outbox).filter_by(case_id=st.case_id).order_by(Outbox.id.desc()).first().body.lower()
    assert "ruby" in message and "aed 7,000" in message
    assert "common sizes are" not in message and "0.25, 0.5, 0.75 or 1" not in message

    prior_message_count = db.query(Outbox).filter_by(case_id=st.case_id).count()
    st = customer_reply(ctx, st.case_id, "same, im not sure - im looking within my budget")
    followup = [
        message.body.lower()
        for message in db.query(Outbox).filter_by(case_id=st.case_id).order_by(Outbox.id)
    ][prior_message_count:]
    assert st.pending_fields == ["stone_carat"] and st.suggestion
    assert any("ruby" in body and "aed 7,000" in body for body in followup), followup
    assert not any("didn't catch" in body or "sorry" in body or "diamond" in body for body in followup), followup
    assert any("guidance rather than guessing" in body and "ask the jeweller" in body for body in followup), followup

    st = customer_reply(ctx, st.case_id, "yes")
    assert st.pending_fields == ["colour"]
    assert st.spec.centre_stone().carat_each == suggestion
    st = customer_reply(ctx, st.case_id, "yellow gold")
    assert st.waiting == "jeweller"
    assert st.spec.centre_stone().carat_each == suggestion


def test_customer_can_ask_the_jeweller_to_recommend_a_budget_fitting_stone_size(ctx, db):
    st = start_case(ctx, "22K yellow gold ring size 7 with a ruby, budget AED 7,000")
    assert st.pending_fields == ["stone_carat"] and st.suggestion

    st = customer_reply(ctx, st.case_id, "Please ask the jeweller to recommend a size within my budget")

    assert st.waiting == "jeweller"
    assert st.escalation == "customer_requested_stone_size_recommendation"
    assert db.query(QuoteRow).filter_by(case_id=st.case_id).count() == 0
    message = db.query(Outbox).filter_by(case_id=st.case_id).order_by(Outbox.id.desc()).first().body.lower()
    assert "ruby" in message and "aed 7,000" in message and "before any quote" in message


def test_budgeted_mixed_stone_sizes_go_to_jeweller_instead_of_a_generic_carat_menu(ctx, db):
    st = start_case(
        ctx,
        "22K gold ring size 7 with a ruby centre stone and two diamond side stones, budget AED 7,000",
    )

    assert st.waiting == "jeweller"
    assert st.escalation == "budgeted_stone_sizes_require_jeweller"
    messages = [m.body.lower() for m in db.query(Outbox).filter_by(case_id=st.case_id).order_by(Outbox.id)]
    assert any("budget of aed 7,000" in body and "jeweller" in body for body in messages)
    assert not any("common sizes are" in body or "what size would you like" in body for body in messages)
