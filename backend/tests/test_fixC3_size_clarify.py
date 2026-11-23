from app.messages.greetings import strip_greeting
"""An ambiguous size ("somewhere around 6 or 7") gets one clarifying question naming the two candidates, the same pattern as the
hedged karat's read-back, before anything escalates (it used to repeat "What is your ring size?" and then escalate)."""
from decimal import Decimal as D

from app.db.models import Outbox
from app.messages.quick import quick_replies
from app.planner.loop import customer_reply, start_case

FIRST = "I love this 18K rose gold ring with a 0.5 carat diamond"
AMBIGUOUS = "somewhere around 6 or 7"


def questions(db):
    return [strip_greeting(m.body) for m in db.query(Outbox).filter_by(kind="question").order_by(Outbox.id)]


def test_an_ambiguous_size_gets_one_clarifying_question_naming_both_sizes(ctx, db):
    st = start_case(ctx, FIRST)
    assert st.pending_fields == ["size"] and questions(db)[-1].startswith("What is your ring size?")
    st = customer_reply(ctx, st.case_id, AMBIGUOUS)
    assert st.spec.size.value is None and st.spec.size_candidates == [D(6), D(7)]  # neither is picked for them
    assert st.pending_fields == ["size"] and st.escalation is None  # not escalated: it asks once more, differently
    last = questions(db)[-1]
    assert not last.startswith("What is your ring size?") and "6 or 7" in last and "Which one" in last
    assert st.ask_attempts["size"] == 2


def test_answering_the_clarifying_question_settles_the_size_and_the_case_moves_on(ctx, db):
    st = start_case(ctx, FIRST)
    st = customer_reply(ctx, st.case_id, AMBIGUOUS)
    st = customer_reply(ctx, st.case_id, "7")
    assert st.spec.size.value.number == D(7) and st.spec.size.source.value == "customer_answer" and st.spec.size_candidates == []
    assert st.escalation is None and "size" not in st.pending_fields


def test_still_ambiguous_after_the_one_clarification_goes_to_the_jeweller_as_before(ctx, db):
    st = start_case(ctx, FIRST)
    st = customer_reply(ctx, st.case_id, AMBIGUOUS)
    st = customer_reply(ctx, st.case_id, "like 6 or 7 honestly")
    assert st.escalation == "customer_did_not_answer:size" and st.waiting == "jeweller"
    assert len(questions(db)) == 2  # the generic question and exactly one clarification, nothing repeated a third time


def test_a_first_message_that_is_already_ambiguous_is_clarified_immediately(ctx, db):
    st = start_case(ctx, "18K rose gold ring, 0.5 carat diamond, ring size 6 or 7")
    assert st.pending_fields == ["size"] and "6 or 7" in questions(db)[-1]


def test_the_arabic_clarifying_question_and_the_quick_replies(ctx, db):
    st = start_case(ctx, "خاتم ذهب وردي عيار 18 بألماسة 0.5 قيراط")
    st = customer_reply(ctx, st.case_id, "مقاس ٦ أو ٧")
    assert st.spec.size_candidates == [D(6), D(7)]
    last = questions(db)[-1]
    assert "أيهما" in last and "٦ أو ٧" in last and not any(c.isascii() and c.isdigit() for c in last)
    chips = quick_replies(["size"], None, "en", [], [D(6), D(7)])
    assert [(c["label"], c["value"]) for c in chips] == [("6", "6"), ("7", "7")]
    assert [c["label"] for c in quick_replies(["size"], None, "ar", [], [D(6), D(7)])] == ["٦", "٧"]
    assert [c["value"] for c in quick_replies(["size"], None, "en", [], [])] == ["__size_help__", "I don't know my size, I will decide later"]  # no candidates: only the size helpers, no invented sizes
