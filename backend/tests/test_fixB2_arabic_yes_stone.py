"""F3-1 / F3-3: "نعم، ألماس" (yes, diamond) must be understood, even with no LLM on that turn, and a read-back is never
combined with an open question."""
from app.db.models import Outbox
from app.planner.loop import customer_reply, start_case
from app.spec import rules

FIRST = "مقاس 14، وش يصير لو حطينا 3 فصوص فقط بدل اللي بالصورة؟"
HEDGED = "ما أدري، يمكن 18؟"  # "I don't know, maybe 18?"
YES_DIAMOND = "نعم، ألماس"


def questions(db):
    return [m.body for m in db.query(Outbox).filter_by(kind="question").order_by(Outbox.id)]


def test_a_readback_is_asked_alone_not_together_with_the_stone_question(ctx, db):
    st = start_case(ctx, FIRST)
    st = customer_reply(ctx, st.case_id, HEDGED)
    assert st.pending_fields == ["karat"] and st.confirming == ["karat"]  # F3-3: the read-back, on its own
    assert "ألماس" not in questions(db)[-1]  # no stone-type question in the same message


def test_yes_diamond_confirms_the_karat_and_types_the_stones_in_one_reply(ctx, db):
    st = start_case(ctx, FIRST)
    st = customer_reply(ctx, st.case_id, HEDGED)
    st = customer_reply(ctx, st.case_id, YES_DIAMOND)  # the rules path: no LLM on this turn
    assert st.spec.karat.confidence == 1.0 and st.spec.karat.source.value == "customer_answer"
    assert st.escalation is None, st.escalation  # F3-1: was customer_did_not_answer:side_stone_type
    side = [s for s in st.spec.stones.value if s.role == "side"][0]
    assert side.type == "diamond" and side.p("type").source == "customer_answer"


def test_yes_diamond_to_the_stone_question_alone_is_read_too(ctx, db):
    st = start_case(ctx, FIRST)
    st = customer_reply(ctx, st.case_id, "18 عيار، خاتم")
    assert "side_stone_type" in st.pending_fields
    st = customer_reply(ctx, st.case_id, YES_DIAMOND)
    side = [s for s in st.spec.stones.value if s.role == "side"][0]
    assert side.type == "diamond" and "side_stone_type" not in st.pending_fields


def test_basic_arabic_yes_no_and_stone_words_work_on_the_rules_path():
    for word, stone in (("ألماس", "diamond"), ("الماس", "diamond"), ("ياقوت", "ruby"), ("ياقوت أحمر", "ruby"),
                        ("ياقوت أزرق", "sapphire"), ("سفير", "sapphire"), ("زمرد", "emerald"), ("لؤلؤ", "pearl")):
        assert rules.parse_answer("side_stone_type", word, None) == stone, word
    for yes in ("نعم", "ايوه", "أكيد", "تمام", "نعم، ألماس"):
        assert rules.is_affirmative(yes), yes
    for no in ("لا", "لا، ياقوت"):
        assert not rules.is_affirmative(no), no
    assert rules.has_more_than_yes(YES_DIAMOND) and not rules.has_more_than_yes("نعم") and not rules.has_more_than_yes("yes")
