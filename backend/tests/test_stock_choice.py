"""The stock-or-custom choice: the customer-facing question, and the three outcomes (custom only, stock only, both)."""
from app.messages.greetings import strip_greeting
import json
import re
from datetime import datetime
from decimal import Decimal

import pytest

from app.approval.bundle import bundle_of, decide_bundle
from app.approval.edit import QuoteEdits, edit_quote
from app.approval.service import ApprovalError, approve, reject
from app.api.views import conversation
from app.config import Settings
from app.db import models  # noqa: F401
from app.db.base import Base, make_engine, make_session_factory
from app.db.models import JobTicket, Outbox, QuoteBundle, QuoteRow, RateWatch
from app.llm.fake import FakeLLM
from app.messages.quick import quick_replies
from app.planner.loop import advance, customer_reply, load_state, resume, start_case
from app.planner.state import CaseState
from app.planner.stock_choice import (
    ambiguous_pick_number, is_collection_browse_request, is_product_availability_request, offerable,
    parse_choice, parse_pick, quantity_interpretation, requested_quantity,
)
from app.seed import price_book_rows, seed
from app.spec.schema import PhotoReading, Source, Spec
from app.tools.impl import AskIn, MatchIn, ask_customer, match_inventory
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
    first_question = strip_greeting(messages(sctx, "question")[-1].body)
    assert first_question.startswith("Thanks, I’ve noted your ring size. ")
    assert first_question.endswith(QUESTION_EN)
    chips = quick_replies(st.pending_fields, None, "en", [], [], st.stock_options)
    assert [c["label"] for c in chips] == ["Stock options", "Custom quote", "Both"]  # a three-way choice, not free text
    assert [parse_choice(c["value"]) for c in chips] == ["stock", "custom", "both"]


def test_two_separately_sized_rings_are_confirmed_before_stock_choice(sctx):
    st = start_case(sctx, "I need one ring size 7 for me and another size 5 for my partner")

    assert st.pending_fields == ["multi_order_confirm"]
    assert st.pending_multi_order.sizes == ["7", "5"]
    assert quotes(sctx) == []


def test_standalone_collection_request_uses_semantic_browse_intent(sctx):
    cards_before = len(messages(sctx, "stock_options"))
    sctx.settings = sctx.settings.model_copy(update={
        "llm_provider": "groq", "planner_use_llm": False, "llm_talk": False,
    })
    sctx.llm = FakeLLM([json.dumps({"stock_browse": True})])

    st = start_case(sctx, "Show me your collection")

    assert len(messages(sctx, "stock_options")) == cards_before + 1
    assert st.pending_fields == ["stock_pick"] and st.stock_options
    assert "Customer message:" in sctx.llm.calls[0]["user"]


@pytest.mark.parametrize("text", [
    "Show me matches",
    "What do you usually have for anniversary rings?",
    "What designs do you have for engagement rings?",
])
def test_browse_and_availability_paraphrases_are_recognized(text):
    assert is_collection_browse_request(text)


def test_direct_product_availability_question_runs_stock_search():
    assert is_product_availability_request("Do you have any gold bracelets?")


def test_browsing_with_karat_and_colour_preferences_shows_a_ranked_paginated_collection(sctx):
    st = start_case(sctx, "gold ring")
    assert st.pending_fields == ["karat"]
    sctx.settings = sctx.settings.model_copy(update={
        "llm_provider": "groq", "planner_use_llm": False, "llm_talk": False,
    })
    sctx.llm = FakeLLM([json.dumps({
        "stock_browse": True,
        "message_intent": "answer",
        "karat": 24,
        "metal": "gold",
        "colour": "yellow",
        "confirmed_fields": ["karat", "colour"],
    })])
    cards_before = len(messages(sctx, "stock_options"))

    st = customer_reply(
        sctx, st.case_id,
        "24K yellow gold is fine, but I'd like to see the ring collection.",
    )

    assert st.spec.karat.value == 24 and st.spec.colour.value == "yellow"
    assert len(messages(sctx, "stock_options")) == cards_before + 1
    assert len(st.stock_options) == sctx.settings.stock_browse_page_size == 10
    assert st.stock_option_queue
    assert len({option["karat"] for option in st.stock_options}) > 1
    assert len({option["colour"] for option in st.stock_options}) > 1
    assert st.stock_options[0]["score"] >= st.stock_options[-1]["score"]
    card_messages = [message for message in conversation(sctx, st.case_id) if message["kind"] == "stock_options"]
    assert len(card_messages[-1]["options"]) == 10

    first_page = {option["sku"] for option in st.stock_options}
    sctx.llm = None
    sctx.settings = sctx.settings.model_copy(update={"llm_provider": "fake"})
    st = customer_reply(sctx, st.case_id, "More options")

    assert len(st.stock_options) == 10
    assert not first_page.intersection(option["sku"] for option in st.stock_options)
    assert st.stock_option_queue

    second_page = {option["sku"] for option in st.stock_options}
    st = customer_reply(sctx, st.case_id, "More options")
    assert len(st.stock_options) == 2 and not st.stock_option_queue
    assert not (first_page | second_page).intersection(option["sku"] for option in st.stock_options)

    chosen = st.stock_options[0]
    st = customer_reply(sctx, st.case_id, chosen["name_en"])
    assert st.pending_fields == ["pick_confirm"] and st.pick_to_confirm == chosen["sku"]


def test_browsing_with_karat_but_unknown_colour_shows_ranked_cross_colour_stock(sctx):
    st = start_case(sctx, "gold ring")
    assert st.pending_fields == ["karat"]
    sctx.settings = sctx.settings.model_copy(update={
        "llm_provider": "groq", "planner_use_llm": False, "llm_talk": False,
    })
    sctx.llm = FakeLLM([
        json.dumps({
            "stock_browse": False,
            "message_intent": "answer",
            "karat": 22,
            "metal": "gold",
            "confirmed_fields": ["karat"],
        }),
        json.dumps({"stock_browse": True}),
    ])

    st = customer_reply(
        sctx, st.case_id,
        "I'm okay with 22k, but I'd like to see your collection",
    )

    assert st.spec.karat.value == 22 and not st.spec.colour.present
    assert st.pending_fields == ["stock_pick"] and len(st.stock_options) == 10
    assert st.stock_options[0]["karat"] == 22
    assert len({option["colour"] for option in st.stock_options}) > 1
    assert st.stock_options[0]["score"] >= st.stock_options[-1]["score"]
    assert len(messages(sctx, "stock_options")) == 1
    assert not any("no priced, in-stock pieces" in message.body.lower() for message in messages(sctx, "help"))
    assert "colour preference" in messages(sctx, "stock_options")[-1].body.lower()


def test_standalone_browse_while_colour_is_pending_uses_all_available_colours(sctx):
    st = start_case(sctx, "22K gold ring size 7")
    assert st.pending_fields == ["colour"]
    sctx.settings = sctx.settings.model_copy(update={
        "llm_provider": "groq", "planner_use_llm": False, "llm_talk": False,
    })
    sctx.llm = FakeLLM([json.dumps({"stock_browse": True})])

    st = customer_reply(sctx, st.case_id, "I'd like to see the collection")

    assert st.pending_fields == ["stock_pick"] and len(st.stock_options) == 10
    assert st.stock_options[0]["karat"] == 22
    assert len({option["colour"] for option in st.stock_options}) > 1
    assert len(messages(sctx, "stock_options")) == 1
    assert not any("no priced, in-stock pieces" in message.body.lower() for message in messages(sctx, "help"))
    assert "colour preference" in messages(sctx, "stock_options")[-1].body.lower()

    sctx.llm = None
    sctx.settings = sctx.settings.model_copy(update={"llm_provider": "fake"})
    st = customer_reply(sctx, st.case_id, "white gold please")

    assert st.spec.colour.value == "white" and st.stock_options[0]["colour"] == "white"
    assert len(messages(sctx, "stock_options")) == 2


def test_recorded_rate_then_browse_after_karat_confirmation_sends_cards(sctx):
    st = start_case(sctx, "gold ring size 9")
    assert st.pending_fields == ["karat"]
    sctx.settings = sctx.settings.model_copy(update={
        "llm_provider": "groq", "planner_use_llm": False, "llm_talk": False,
    })
    sctx.llm = FakeLLM([
        json.dumps({
            "message_intent": "question",
            "contains_question": True,
            "question_topic": "gold_rates",
            "requested_all_karats": True,
        }),
        json.dumps({"stock_browse": False}),
        json.dumps({
            "message_intent": "answer",
            "karat": 24,
            "confirmed_fields": ["karat"],
            "stock_browse": False,
        }),
        json.dumps({"stock_browse": True}),
    ])

    st = customer_reply(sctx, st.case_id, "whats the price difference for all?")
    assert st.pending_fields == ["karat"]

    st = customer_reply(
        sctx, st.case_id,
        "oh, then 24k is fine for me, but i like to see your ring collections",
    )

    assert st.spec.karat.value == 24
    assert st.pending_fields == ["stock_pick"] and st.stock_options
    assert len(st.stock_options) == 10
    assert len(messages(sctx, "stock_options")) == 1
    card_messages = [message for message in conversation(sctx, st.case_id) if message["kind"] == "stock_options"]
    assert len(card_messages) == 1
    assert len(card_messages[0]["options"]) == 10
    assert all(option["sku"] and option["price"] for option in card_messages[0]["options"])


def test_explicit_browse_replaces_an_existing_narrow_stock_choice_page(sctx):
    st = start_case(sctx, "18K yellow gold ring size 7")
    assert st.stock_step == "answer" and 1 <= len(st.stock_options) <= 3
    sctx.settings = sctx.settings.model_copy(update={
        "llm_provider": "groq", "planner_use_llm": False, "llm_talk": False,
    })
    sctx.llm = FakeLLM([json.dumps({"stock_browse": True})])

    st = customer_reply(sctx, st.case_id, "I'd like to see the ring collection")

    assert st.pending_fields == ["stock_pick"]
    assert len(st.stock_options) == 10
    assert len({option["karat"] for option in st.stock_options}) > 1
    assert len({option["colour"] for option in st.stock_options}) > 1


def test_recorded_browse_request_is_rechecked_when_primary_extraction_misses_it(sctx):
    st = start_case(sctx, "hey, im looking for a new gold ring with diamond in it")
    assert st.pending_fields == ["karat"]

    sctx.settings = sctx.settings.model_copy(update={
        "llm_provider": "groq", "planner_use_llm": False, "llm_talk": False,
    })
    sctx.llm = FakeLLM([
        json.dumps({
            "stock_browse": False,
            "message_intent": "question",
            "contains_question": True,
            "question_topic": "gold_rates",
        }),
        json.dumps({"stock_browse": True}),
    ])
    cards_before = len(messages(sctx, "stock_options"))

    st = customer_reply(sctx, st.case_id, "i dont know, i like to explore your collections")

    assert len(sctx.llm.calls) == 2
    assert len(messages(sctx, "stock_options")) > cards_before
    assert st.pending_fields == ["stock_pick"] and st.stock_options


def test_options_question_during_custom_detail_collection_sends_catalog_cards(sctx):
    sctx.settings = sctx.settings.model_copy(update={"stock_choice_min_score": 0.99})
    st = start_case(sctx, "22K white gold diamond ring size 7")
    assert st.pending_fields == ["stone_carat"]
    assert st.spec.karat.value == 22 and st.spec.colour.value == "white"

    sctx.settings = sctx.settings.model_copy(update={
        "llm_provider": "groq", "planner_use_llm": False, "llm_talk": False,
    })
    sctx.llm = FakeLLM([
        json.dumps({
            "stock_browse": False,
            "message_intent": "question",
            "contains_question": True,
            "question_topic": "options",
        }),
        json.dumps({"stock_browse": False}),
    ])
    cards_before = len(messages(sctx, "stock_options"))

    st = customer_reply(sctx, st.case_id, "I'd like to see your collections.")

    assert len(sctx.llm.calls) == 2
    assert len(messages(sctx, "stock_options")) == cards_before + 1
    assert st.pending_fields == ["stock_pick"] and st.stock_options
    assert st.spec.karat.value == 22 and st.spec.colour.value == "white"
    card_message = next(m for m in conversation(sctx, st.case_id) if m["kind"] == "stock_options")
    assert card_message["options"]
    assert any(option["colour"] == "white" for option in card_message["options"])
    assert len({option["colour"] for option in card_message["options"]}) > 1
    assert card_message["options"][0]["colour"] == "white"
    mismatch_notes = [message["body"] for message in conversation(sctx, st.case_id) if message["kind"] == "status"]
    assert any("none of these pieces is 22K" in body and "18K" in body for body in mismatch_notes)


def test_browse_intent_wins_over_stale_gold_rate_classification(sctx):
    st = start_case(sctx, REQUEST)
    sctx.settings = sctx.settings.model_copy(update={
        "llm_provider": "groq", "planner_use_llm": False, "llm_talk": False,
    })
    sctx.llm = FakeLLM([json.dumps({
        "stock_browse": True,
        "message_intent": "question",
        "contains_question": True,
        "question_topic": "gold_rates",
    })])
    cards_before = len(messages(sctx, "stock_options"))
    statuses_before = len(messages(sctx, "status"))

    st = customer_reply(sctx, st.case_id, "i like to see your collection first")

    assert len(messages(sctx, "stock_options")) == cards_before + 1
    assert len(messages(sctx, "status")) == statuses_before
    assert st.pending_fields == ["stock_pick"] and st.stock_options


def test_collection_first_is_not_parsed_as_a_pick_of_the_first_stock_piece(sctx):
    st = start_case(sctx, REQUEST)
    sctx.settings = sctx.settings.model_copy(update={
        "llm_provider": "groq", "planner_use_llm": False, "llm_talk": False,
    })
    sctx.llm = FakeLLM([json.dumps({"stock_browse": True})])
    st = customer_reply(sctx, st.case_id, "Show me the stock options")
    assert st.pending_fields == ["stock_pick"]
    cards_before = len(messages(sctx, "stock_options"))
    statuses_before = len(messages(sctx, "status"))
    sctx.llm = FakeLLM([json.dumps({
        "stock_browse": True,
        "message_intent": "question",
        "contains_question": True,
        "question_topic": "gold_rates",
    })])

    st = customer_reply(sctx, st.case_id, "I like to see your collection first")

    assert len(messages(sctx, "stock_options")) == cards_before + 1
    assert len(messages(sctx, "status")) == statuses_before
    assert st.pending_fields == ["stock_pick"] and st.stock_options


def test_recognized_browse_never_gets_a_promise_without_stock_cards(sctx):
    st = start_case(sctx, "18K rose gold ring")
    sctx.settings = sctx.settings.model_copy(update={
        "llm_provider": "groq", "stock_choice_enabled": False, "planner_use_llm": False, "llm_talk": False,
    })
    sctx.llm = FakeLLM([json.dumps({"stock_browse": True})])

    st = customer_reply(sctx, st.case_id, "I'd like to browse the collection.")

    assert not messages(sctx, "stock_options")
    assert messages(sctx, "help")[-1].body == (
        "I can't display stock cards at this stage, so I haven't shown any. Your current request is unchanged."
    )
    assert st.pending_fields == ["size"]


def test_general_custom_made_ring_opens_with_a_size_question_without_stock_search(sctx):
    sctx.settings = sctx.settings.model_copy(update={
        "llm_provider": "groq", "planner_use_llm": False, "llm_talk": False,
    })
    sctx.llm = FakeLLM([
        json.dumps({"piece_type": "ring", "metal": "gold", "custom_build": True}),
    ])

    st = start_case(sctx, "i need a of gold ring to be made for my wedding")

    assert not st.stock_choice_first
    assert st.defer_to_stock is False
    assert st.pending_fields == ["size"]
    assert len(sctx.llm.calls) == 1
    assert not messages(sctx, "stock_options")
    assert not any("couldn't find suitable priced pieces" in m.body.lower()
                   for m in messages(sctx, "help"))
    first_question = messages(sctx, "question")[-1].body.lower()
    assert "ring size" in first_question
    assert "stock options" not in first_question and "custom quote" not in first_question


def test_compare_stock_and_custom_request_uses_the_choice_instead_of_browsing_immediately(sctx):
    sctx.settings = sctx.settings.model_copy(update={
        "llm_provider": "groq", "planner_use_llm": False, "llm_talk": False,
    })
    sctx.llm = FakeLLM([json.dumps({
        "piece_type": "ring",
        "metal": "gold",
        "stock_browse": True,
        "custom_build": True,
    })])

    st = start_case(sctx, "I want to compare a ready-made ring with one made to my exact details.")

    assert st.stock_step == "answer"
    assert st.pending_fields == ["stock_choice"]
    assert not messages(sctx, "stock_options")
    assert "both" in messages(sctx, "question")[-1].body.lower()


def test_ring_size_volunteered_during_stock_custom_choice_is_recorded_not_read_as_an_option_number(sctx):
    st = start_case(sctx, REQUEST)
    assert st.pending_fields == ["stock_choice"]
    sctx.settings = sctx.settings.model_copy(update={
        "llm_provider": "groq", "planner_use_llm": False, "llm_talk": False,
    })
    sctx.llm = FakeLLM([
        json.dumps({
            "message_intent": "answer",
            "multiple_values": [{
                "field": "size",
                "values": ["9", "60"],
                "relation": "alternatives",
            }],
        }),
        json.dumps({"stock_browse": False}),
    ])

    st = customer_reply(sctx, st.case_id, "My ring size is US 9 (EU 60)")

    assert st.spec.size.value.number == Decimal("9")
    assert st.pending_fields == ["stock_choice"]
    questions = messages(sctx, "question")
    assert "size 9" in questions[-1].body.lower()  # the size just given is said back
    assert questions[-1].body != questions[-2].body
    assert not any("what the number means" in m.body.lower() for m in messages(sctx, "question"))


def test_initial_different_ring_sizes_are_clarified_before_the_next_pending_field(sctx):
    sctx.settings = sctx.settings.model_copy(update={
        "llm_provider": "groq", "planner_use_llm": False, "llm_talk": False,
    })
    sctx.llm = FakeLLM([json.dumps({
        "piece_type": "ring",
        "multiple_values": [{
            "field": "size",
            "values": ["9", "9.5"],
            "relation": "separate_items",
        }],
    })])

    st = start_case(sctx, "My ring size is US 9, actually maybe US 9.5")

    assert st.pending_fields == ["size"]
    assert not st.spec.size.present
    assert "which size should i use" in messages(sctx, "question")[-1].body.lower()


def test_initial_us_eu_ring_size_equivalents_do_not_trigger_clarification(sctx):
    sctx.settings = sctx.settings.model_copy(update={
        "llm_provider": "groq", "planner_use_llm": False, "llm_talk": False,
    })
    sctx.llm = FakeLLM([json.dumps({
        "piece_type": "ring",
        "multiple_values": [{
            "field": "size",
            "values": ["9", "60"],
            "relation": "alternatives",
        }],
    })])

    st = start_case(sctx, "My ring size is US 9 (EU 60)")

    assert st.spec.size.value.number == Decimal("9")
    assert not any("more than one value" in m.body.lower() for m in messages(sctx, "question"))


def test_uk_letter_ring_size_is_clarified_instead_of_skipped(sctx):
    sctx.settings = sctx.settings.model_copy(update={
        "llm_provider": "groq", "planner_use_llm": False, "llm_talk": False,
    })
    sctx.llm = FakeLLM([json.dumps({"piece_type": "ring"})])

    st = start_case(sctx, "My ring size is UK R")

    assert st.pending_fields == ["size"]
    assert "us or eu size" in messages(sctx, "question")[-1].body.lower()
    assert not st.spec.size.present


def test_initial_approximate_weight_is_recorded_and_acknowledged(sctx):
    sctx.settings = sctx.settings.model_copy(update={
        "llm_provider": "groq", "planner_use_llm": False, "llm_talk": False,
    })
    sctx.llm = FakeLLM([json.dumps({"piece_type": "ring"})])

    st = start_case(sctx, "the ring should weigh about 5 grams, so like 0.18 oz")

    assert st.target_weight_g == "5"
    assert "approximate target weight of 5 g" in messages(sctx, "question")[-1].body.lower()


def test_choosing_custom_releases_the_early_choice_and_starts_detail_questions(sctx):
    sctx.settings = sctx.settings.model_copy(update={
        "llm_provider": "groq", "planner_use_llm": False, "llm_talk": False,
    })
    sctx.llm = FakeLLM([json.dumps({
        "piece_type": "ring",
        "metal": "gold",
        "stones": [{"type": "diamond", "count": 1, "role": "center"}],
    })])
    st = start_case(sctx, "Hi, I'm looking for a gold ring with a diamond.")
    sctx.llm = FakeLLM([
        json.dumps({"stock_browse": False}),
        json.dumps({"stock_browse": False}),
    ])

    st = customer_reply(sctx, st.case_id, "Custom quote")

    assert not st.stock_choice_first
    assert st.pending_fields and st.pending_fields != ["stock_choice"]


def test_clearly_custom_incomplete_request_skips_stock_or_custom_choice(sctx):
    sctx.settings = sctx.settings.model_copy(update={
        "llm_provider": "groq", "planner_use_llm": False, "llm_talk": False,
    })
    sctx.llm = FakeLLM([
        json.dumps({"piece_type": "ring", "metal": "gold", "custom_build": True}),
        json.dumps({"choice": "custom"}),
    ])

    st = start_case(sctx, "Please make a gold ring to my exact custom specifications.")

    assert not st.stock_choice_first
    assert st.pending_fields != ["stock_choice"]
    assert st.pending_fields


def test_explicit_browse_can_show_priced_stock_below_the_match_threshold(tmp_path):
    ctx = make_ctx(tmp_path, stock_choice_min_score=0.99)
    st = start_case(ctx, REQUEST)
    out = match_inventory(ctx, MatchIn(spec=st.spec))

    assert offerable(out, ctx.settings) == []
    assert offerable(out, ctx.settings, allow_below_threshold=True)


@pytest.mark.parametrize("text", [
    "Could you put the pieces you currently have in front of me so I can decide?",
    "Let me browse what is already on your shelves before I choose.",
    "I would rather pick from something you can hand over now; what can I see?",
    "Show me what is available to take home and I will select from those.",
    "I want to choose among the designs you already have.",
])
def test_stock_browse_paraphrases_follow_the_semantic_classification(sctx, text):
    st = start_case(sctx, REQUEST)
    cards_before = len(messages(sctx, "stock_options"))
    sctx.settings = sctx.settings.model_copy(update={
        "llm_provider": "groq", "planner_use_llm": False, "llm_talk": False,
    })
    sctx.llm = FakeLLM([json.dumps({"stock_browse": True})])

    st = customer_reply(sctx, st.case_id, text)

    assert len(messages(sctx, "stock_options")) == cards_before + 1
    assert st.pending_fields == ["stock_pick"] and st.stock_options
    prompt = sctx.llm.calls[0]["user"]
    assert text in prompt
    assert "Full conversation history" in prompt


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
    assert parse_pick("SKU-1001", opts) == "SKU-1001"
    assert parse_pick("the first one", opts) == "SKU-1001" and parse_pick("the second one", opts) == "SKU-1005"
    assert parse_pick("I like to see your collection first", opts) is None
    assert parse_pick("option 3", opts) == "SKU-1007" and parse_pick("3", opts) is None
    assert parse_pick("None of these, a custom quote", opts) == "custom"
    assert parse_pick("I'm not sure", opts) is None


def test_pick_confirmation_responds_to_the_customer_message(sctx):
    sctx.settings = sctx.settings.model_copy(update={"llm_talk": True})
    st = to_pick(sctx, "Stock options")
    chosen = st.stock_options[2]
    customer_message = "wow, the 3rd one is same as the one i sent you"
    captured = {}

    def write_reply(_system, prompt):
        captured.update(json.loads(prompt))
        return json.dumps({
            "text": "I'm glad it feels like a match to your reference. The {piece} is {karat}K {colour} gold, "
                    "AED {total} including VAT. Would you like me to send it to the jeweller for approval?"
        })

    sctx.llm = FakeLLM(write_reply)
    st = customer_reply(sctx, st.case_id, customer_message)

    reply = messages(sctx, "question")[-1].body
    assert captured["customer_said"] == customer_message
    assert "match to your reference" in reply
    assert chosen["name_en"] in reply and f"{Decimal(str(chosen['total'])):,.2f}" in reply
    assert "Would you like me to send it to the jeweller for approval?" in reply
    assert st.pending_fields == ["pick_confirm"]


def test_followup_can_acknowledge_the_karat_the_customer_just_repeated(sctx):
    sctx.settings = sctx.settings.model_copy(update={"llm_talk": True})
    spec = Spec()
    for field, value in (("piece_type", "bangle"), ("metal", "gold"), ("karat", 24), ("colour", "yellow")):
        attr = getattr(spec, field)
        attr.value, attr.confidence, attr.source = value, 1.0, Source.CUSTOMER_MODIFICATION
    spec.based_on_sku, spec.based_on_name = "SKU-3005", "18K thin gold bangle"
    spec.refresh()
    seen = {}

    def write_reply(_system, prompt):
        seen.update(json.loads(prompt))
        return json.dumps({"text": "I've noted {karat}K for your chosen design. What is your bangle size, in inches?"})

    sctx.llm = FakeLLM(write_reply)
    result = ask_customer(sctx, AskIn(spec=spec, language="en",
                                      customer_said="no, can you make the 3rd option with 24K?"))

    assert "karat" in seen["optional"] and seen["facts"]["based_on_design"] == "18K thin gold bangle"
    assert result.message == "I've noted 24K for your chosen design. What is your bangle size, in inches?"


def test_two_tone_photo_note_uses_customer_facing_wording(sctx):
    spec = Spec(photo=PhotoReading(available=True, metal_colour="two_tone"))
    spec.colour.value, spec.colour.confidence, spec.colour.source = "yellow", 1.0, Source.PHOTO
    state = CaseState(case_id="C-2026-0999", spec=spec)
    from app.planner.loop import acknowledge_photo

    acknowledge_photo(sctx, state)
    assert state.photo_note_colour == "two-tone"


def test_numeric_stock_replies_separate_indexes_from_quantities():
    opts = [{"sku": "A", "name_en": "Ring one"}, {"sku": "B", "name_en": "Ring two"},
            {"sku": "C", "name_en": "Ring three"}]
    assert ambiguous_pick_number("I want 2", opts) == 2
    assert ambiguous_pick_number("option 2", opts) is None
    assert ambiguous_pick_number("the second one", opts) is None
    assert ambiguous_pick_number("18K ring size 7", opts) is None
    assert requested_quantity("the 3rd one as count 2") == 2
    assert requested_quantity("two pieces of this one") == 2
    assert requested_quantity("٢ قطع") == 2
    assert quantity_interpretation("i want 2 of em") == (2, 0.65)
    assert quantity_interpretation("I want two complete rings") == (2, 0.95)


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


def test_stock_options_quick_reply_is_handled_as_stock_choice(sctx):
    st = start_case(sctx, REQUEST)

    st = customer_reply(sctx, st.case_id, "Stock options")

    assert st.stock_choice == "stock"
    assert st.stock_step == "pick_answer"
    assert st.pending_fields == ["stock_pick"]
    assert st.stock_options and messages(sctx, "stock_options")
    assert not messages(sctx, "status")


def test_customer_can_switch_from_stock_version_back_to_custom_estimate(sctx):
    st = start_case(sctx, REQUEST)
    st = customer_reply(sctx, st.case_id, "Custom quote")
    custom_quote = quotes(sctx)[0]
    assert custom_quote.kind == "range"

    stock_quote = edit_quote(
        sctx, custom_quote.id, "jeweller", QuoteEdits(sku=st.stock_options[0]["sku"]),
    )
    assert stock_quote.kind == "exact" and stock_quote.status == "pending_approval"

    st = customer_reply(sctx, st.case_id, "actually let's go back to the custom estimate")

    restored = sctx.session.get(QuoteRow, st.quote_id)
    assert restored.kind == "range" and restored.request_json["sku"] is None
    assert restored.supersedes == stock_quote.id
    assert stock_quote.status == "superseded"
    assert st.quote_status == "pending_approval" and st.waiting == "jeweller"
    assert "use the custom estimate instead" in messages(sctx, "status")[-1].body.lower()


def test_collection_requests_show_stock_cards_even_during_an_active_pick(sctx):
    st = start_case(sctx, REQUEST)
    cards_before = len(messages(sctx, "stock_options"))
    sctx.settings = sctx.settings.model_copy(update={
        "llm_provider": "groq", "planner_use_llm": False, "llm_talk": False,
    })
    sctx.llm = FakeLLM([
        json.dumps({"stock_browse": True}),
        json.dumps({"message_intent": "answer"}),
        json.dumps({"stock_browse": False}),
        json.dumps({"stock_browse": True}),
    ])

    st = customer_reply(sctx, st.case_id, "Show me your collection")
    assert len(messages(sctx, "stock_options")) > cards_before
    assert st.pending_fields == ["stock_pick"] and st.escalation is None

    chosen = st.stock_options[0]
    st = customer_reply(sctx, st.case_id, chosen["name_en"])
    assert st.pending_fields == ["pick_confirm"]
    cards_before = len(messages(sctx, "stock_options"))

    st = customer_reply(sctx, st.case_id, "Show me all")
    assert len(messages(sctx, "stock_options")) > cards_before
    assert st.pending_fields == ["stock_pick"] and st.pick_to_confirm is None
    assert st.escalation is None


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
