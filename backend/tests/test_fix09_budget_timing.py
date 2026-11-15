"""Fix 9 (F3.2): the optional budget is asked once, alone, after the required questions - never on the first turn."""
from app.db.models import Outbox
from app.planner.loop import customer_reply, start_case

CASE3_FIRST = "مقاس 14، وش يصير لو حطينا 3 فصوص فقط بدل اللي بالصورة؟"
CASE3_REPLY = "ما أدري، يمكن 18؟ والميزانية ما حددتها"  # "I don't know, maybe 18? And I haven't set a budget"


def questions(db):
    return [m.body for m in db.query(Outbox).filter_by(kind="question").order_by(Outbox.id)]


def test_the_first_turn_never_asks_for_a_budget(ctx, db):
    st = start_case(ctx, "gold ring")
    assert "karat" in st.pending_fields and "budget_aed" not in st.pending_fields
    assert st.ask_attempts.get("budget_aed", 0) == 0
    st = start_case(ctx, CASE3_FIRST)
    assert "budget_aed" not in st.pending_fields and st.ask_attempts.get("budget_aed", 0) == 0


def test_case3_budget_waits_until_karat_and_stones_are_settled_then_is_asked_once(ctx, db):
    st = start_case(ctx, CASE3_FIRST)
    st = customer_reply(ctx, st.case_id, CASE3_REPLY)  # hedged karat, and "no budget" said in passing
    assert "budget_aed" not in st.pending_fields and "karat" in st.pending_fields
    st = customer_reply(ctx, st.case_id, "خاتم ذهب وردي عيار 18")
    assert "budget_aed" not in st.pending_fields  # the side stones are still to be asked
    for reply in ("ألماس", "0.02 قيراط"):
        st = customer_reply(ctx, st.case_id, reply)
    assert st.pending_fields == ["budget_aed"]  # everything required is settled: now, once, on its own
    st = customer_reply(ctx, st.case_id, "ما عندي ميزانية")
    assert "budget_aed" not in st.pending_fields and st.ask_attempts["budget_aed"] == 1
    assert sum("ميزانية" in q for q in questions(db)) == 1  # asked exactly once, in Arabic


def test_a_complete_request_goes_straight_to_the_quote(ctx, db):
    st = start_case(ctx, "18K rose gold ring size 12")
    assert st.waiting == "jeweller" and st.ask_attempts.get("budget_aed", 0) == 0
