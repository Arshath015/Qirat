"""Model readings must be grounded in what the customer wrote (found live, not by the offline tests)."""
import json

import pytest

from app.config import Settings
from app.llm.fake import FakeLLM
from app.spec.extract import extract

S = Settings()


def read(text, existing=None, **llm):
    return extract(text, llm=FakeLLM([json.dumps(llm)]), settings=S, existing=existing)


def test_an_earlier_value_echoed_as_an_alternative_is_not_a_set_of_alternatives():
    # "actually make it 18k": the model lists the earlier 22 next to the new 18; only 18 is in the message
    out = read("actually make it 18k", multiple_values=[{"field": "karat", "values": ["22", "18"], "relation": "alternatives"}])
    assert out.multiple_values == []


def test_real_alternatives_written_in_the_message_are_kept():
    out = read("maybe 18k or 22k", multiple_values=[{"field": "karat", "values": ["18", "22"], "relation": "alternatives"}])
    assert [e.values for e in out.multiple_values] == [["18", "22"]]
    out = read("My ring size is US 9 (EU 60)", multiple_values=[{"field": "size", "values": ["9", "60"], "relation": "alternatives"}])
    assert [e.values for e in out.multiple_values] == [["9", "60"]]


def test_a_value_the_model_invented_is_dropped_from_the_set():
    out = read("18k or 21k", multiple_values=[{"field": "karat", "values": ["18", "21", "24"], "relation": "alternatives"}])
    assert [e.values for e in out.multiple_values] == [["18", "21"]]


def test_alternatives_written_as_words_are_kept():
    out = read("I'm weighing eighteen against twenty-two carat", multiple_values=[
        {"field": "karat", "values": ["18", "22"], "relation": "alternatives"}])
    assert [e.values for e in out.multiple_values] == [["18", "22"]]


def test_a_karat_the_model_picked_from_two_offered_is_not_the_customers_choice():
    first = read("gold ring").spec
    out = read("either 22 or 24", existing=first, karat=22, selected_karat=22, message_intent="answer")
    # asked about the karat; the customer named two and chose neither
    out = extract("either 22 or 24", llm=FakeLLM([json.dumps({"karat": 22, "message_intent": "answer"})]), settings=S,
                  existing=first, asked=["karat"])
    assert out.spec.karat_candidates == [22, 24] and out.spec.karat.hedged
    assert "karat" in out.spec.needs_question()


def test_either_x_or_y_is_two_karats_even_when_the_karat_was_not_the_question():
    first = read("gold ring").spec
    out = extract("either 22 or 24", llm=FakeLLM([json.dumps({"karat": 22, "message_intent": "answer"})]), settings=S,
                  existing=first, asked=["size"])
    assert out.spec.karat_candidates == [22, 24] and "karat" in out.spec.needs_question()


def test_two_offered_karats_are_asked_as_a_choice_not_read_back_as_one_of_them():
    # found in the browser: "either 22 or 24 karat" was answered "is it 24K?" (a pick the customer never made)
    from tests.bible_runner import run_conversation
    import tempfile
    from pathlib import Path
    shop = Settings(stock_choice_enabled=True, confirm_before_quote_enabled=True, llm_talk=False, planner_use_llm=False)
    scenario = {"id": "G1", "category": "either_or", "turns": [
        {"say": "I want a solitaire ring, either 22 or 24 karat, size 7", "expect": {"includes": ["22K or 24K"], "excludes": ["is it 24K", "is it 22K"]}}]}
    result = run_conversation(shop, scenario, Path(tempfile.mkdtemp()), offline=True)
    assert result["passed"], result["reason"]


def test_a_karat_stated_while_pieces_are_shown_is_not_a_pick_of_the_only_piece_in_that_karat():
    # recorded replay C004, live: "umm let's say 22k for now" was taken as choosing the one 22K piece on show
    from app.planner.stock_choice import parse_pick
    options = [{"sku": "A", "name_en": "Gold ring", "karat": 22, "colour": "yellow", "stones": ["emerald"], "total": "1"},
               {"sku": "B", "name_en": "White band", "karat": 18, "colour": "white", "stones": [], "total": "2"}]
    assert parse_pick("umm let's say 22k for now", options) is None
    assert parse_pick("22k", options) is None
    assert parse_pick("the 22k one", options) == "A"


def test_a_choice_the_customer_left_open_is_asked_before_any_other_field():
    # recorded replay C172, live: after "either 22 or 24" the next question was the ring size (the chooser picked another field)
    from types import SimpleNamespace
    from app.spec.schema import Spec
    from app.tools.impl import AskIn, _choose_question_field
    spec = Spec()
    spec.karat_candidates = [22, 24]
    ctx = SimpleNamespace(llm=object(), settings=Settings(planner_use_llm=True, llm_provider="groq"))
    field, _decided_by, _why = _choose_question_field(ctx, AskIn(spec=spec), ["size", "karat"])
    assert field == "karat"


def test_asking_for_news_while_the_price_waits_gets_the_status_not_a_recap():
    # bible C097, live: the model read "any news?" as asking for the details
    from types import SimpleNamespace
    from app.planner import loop
    added = []
    ctx = SimpleNamespace(session=SimpleNamespace(add=added.append), llm=None, settings=S, now=lambda: None)
    state = SimpleNamespace(price_failure="no rate", pending_fields=[], language="en", case_id="C", history=[])
    loop._post_response(ctx, state, "details_answer", "any news?", summary="21K")
    assert "pricing" in added[0].body


def test_two_separate_pieces_is_not_read_as_comparing_the_two_karats():
    from types import SimpleNamespace
    from app.planner.loop import _wants_two_separate_pieces
    from app.spec.schema import Spec
    spec = Spec()
    spec.karat_candidates = [22, 24]
    state = SimpleNamespace(pending_fields=["karat"], spec=spec)
    assert _wants_two_separate_pieces(state, "Two separate pieces")
    assert _wants_two_separate_pieces(state, "قطعتين منفصلتين")
    for other in ("Just one piece, in 22K", "give me both", "compare two pieces", "not two separate pieces, just 22k"):
        assert not _wants_two_separate_pieces(state, other), other


@pytest.mark.parametrize("text", ["\u0639\u064a\u0627\u0631 22 \u0623\u0648 24", "either 22 or 24 karat", "karat 22 or 24"])
def test_two_karats_sharing_one_karat_word_are_neither_sizes_nor_a_pick(text):
    # bible C290: while the ring size was the open question, the Arabic form was read as two sizes and 22 was recorded
    from app.spec import rules
    spec = extract(text, llm=None, settings=S, asked=["size"]).spec
    assert spec.karat_candidates == [22, 24] and spec.size_candidates == [] and not spec.size.present
    assert not spec.karat.present or spec.karat.hedged
    assert rules.extract_size_alternatives(rules.prepare("18k ring, size 14 or 15")) == [14, 15]
