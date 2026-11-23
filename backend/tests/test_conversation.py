"""LLM understanding and LLM-written replies, with the rule that no number comes from the model."""
from app.messages.greetings import strip_greeting
import json
from decimal import Decimal as D

import pytest

from app.config import Settings
from app.db.models import AuditLog, Outbox
from app.llm.fake import FakeLLM
from app.llm.talk import compose, number_words_in, validate_generated
from app.messages import templates as T
from app.messages.quick import quick_replies
from app.planner.loop import customer_reply, start_case
from app.pricing.suggest import suggest_centre_carat, stone_request_for_fit
from app.pricing.types import StoneRequest
from app.spec.extract import extract
from app.spec.rules import extract_rules, is_affirmative, parse_answer

S = Settings()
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
    ctx.llm = FakeLLM(lambda s, u: json.dumps({"text": "بالتأكيد. " + json.loads(u)["draft"]}) if '"draft"' in u else "{}")
    st = start_case(ctx, "خاتم ذهب عيار ١٨ وردي")
    body = strip_greeting(db.query(Outbox).filter_by(kind="question").one().body)
    assert body.startswith("بالتأكيد") and "مقاس" in body and st.language == "ar"


def test_quick_replies_for_each_kind_of_question():
    assert [q["value"] for q in quick_replies(["karat"], None, "en")] == ["24K", "22K", "21K", "18K", "14K", "9K"]
    assert {q["label"] for q in quick_replies(["colour"], None, "en")} == {"Yellow gold", "White gold", "Rose gold"}
    stone = quick_replies(["stone_carat"], {"carat": "0.30"}, "en")
    assert stone[0]["value"] == "yes" and "0.25 ct" in [q["label"] for q in stone]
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
