"""Fix 8 (F3.1): an Arabic first message gets an Arabic reply, even when the page sent its default language 'en'."""
from app.db.models import Case, Outbox
from app.planner.loop import customer_reply, start_case

AR_FIRST = "مقاس 14، وش يصير لو حطينا 3 فصوص فقط بدل اللي بالصورة؟"


def questions(db):
    return [m for m in db.query(Outbox).filter_by(kind="question").order_by(Outbox.id)]


def test_arabic_first_message_is_answered_in_arabic_even_if_the_page_said_en(ctx, db):
    st = start_case(ctx, AR_FIRST, language="en")  # the chat page sends its UI language, 'en' by default
    assert st.language == "ar" and st.spec.language == "ar"
    assert db.get(Case, st.case_id).language == "ar"
    q = questions(db)[0]
    assert q.language == "ar" and any("؀" <= c <= "ۿ" for c in q.body)
    assert not any("a" <= c.lower() <= "z" for c in q.body.replace("AED", "")), q.body  # no English reply


def test_english_message_stays_english_and_empty_text_keeps_the_page_language(ctx, db):
    assert start_case(ctx, "18K rose gold ring size 12", language="en").spec.language == "en"
    assert start_case(ctx, "", language="ar").language == "ar"


def test_the_language_survives_replies(ctx, db):
    st = start_case(ctx, AR_FIRST, language="en")
    st = customer_reply(ctx, st.case_id, "18")
    assert st.language == "ar" and st.spec.language == "ar"
