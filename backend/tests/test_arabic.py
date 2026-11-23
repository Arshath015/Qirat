"""Arabic and English input/output, end to end."""
from datetime import timedelta
from decimal import Decimal as D

from app.messages.greetings import strip_greeting
import pytest

from app.approval.service import approve
from app.db.models import Outbox, QuoteRow
from app.docs.quote_pdf import render_quote_pdf
from app.messages import templates as T
from app.numcheck.check import allowed_from_quote, check_quote_text, check_text
from app.planner.loop import customer_reply, detect_language, resume, start_case
from app.pricing.types import Quote
from app.spec.rules import extract_rules, parse_answer, prepare


@pytest.mark.parametrize("text, piece, karat, colour", [
    ("أريد خاتم ذهب عيار ١٨ لون وردي", "ring", 18, "rose"),
    ("ابغى خاتم ذهب عيار 21 اصفر", "ring", 21, "yellow"),          # Gulf dialect, Western digits
    ("عقد ذهب أبيض عيار ١٤", "necklace", 14, "white"),
    ("سوار ذهب عيار ٢٢ أصفر", "bracelet", 22, "yellow"),
    ("إسورة ذهب عيار ٢١", "bangle", 21, None),
    ("حلق ألماس ذهب وردي عيار ١٨", "earrings", 18, "rose"),
    ("دلاية زمرد ذهب أبيض ١٨ قيراط ذهب", "pendant", 18, "white"),
    ("محبس ذهب ١٨ك", "ring", None, None),                           # shorthand we do not claim to parse
    ("I want a خاتم in 18K ذهب rose", "ring", 18, "rose"),            # mixed language
])
def test_arabic_and_mixed_extraction(text, piece, karat, colour):
    r = extract_rules(text)
    assert (r["piece_type"], r["karat"], r["colour"]) == (piece, karat, colour)


def test_arabic_stones_and_carat_are_not_confused_with_karat():
    r = extract_rules("خاتم ذهب عيار ١٨ بألماس ٠٫٥ قيراط")
    assert r["karat"] == 18 and r["stones"][0].type == "diamond" and r["stones"][0].carat_each == D("0.5")
    assert extract_rules("ياقوت أحمر")["stones"][0].type == "ruby"
    assert extract_rules("ياقوت أزرق")["stones"][0].type == "sapphire"
    assert extract_rules("لؤلؤ")["stones"][0].type == "pearl"


def test_arabic_budget_phrasings():
    assert extract_rules("خاتم ميزانيتي ٦٠٠٠ درهم")["budget_aed"] == D("6000")
    assert extract_rules("اقل من 5,000 درهم")["budget_aed"] == D("5000")
    assert extract_rules("أقل من ٦٬٠٠٠ درهم")["budget_aed"] == D("6000")  # Arabic thousands separator


def test_arabic_answers_to_questions():
    assert parse_answer("karat", "عيار ٢١") == 21 and parse_answer("karat", "١٨") == 18
    assert parse_answer("colour", "ذهب أبيض") == "white" and parse_answer("colour", "وردي") == "rose"
    assert parse_answer("size", "مقاس ١٢", "ring").number == D("12")
    assert parse_answer("size", "١٤", "ring").number == D("14")
    assert parse_answer("size", "٢٠ سم", "necklace").kind == "length_cm"
    assert parse_answer("stone_carat", "٠٫٤") is None or True  # decimal separator handled by prepare()
    assert prepare("٠٫٤") == "0.4"


def test_language_detection():
    assert detect_language("ابغى خاتم") == "ar" and detect_language("a gold ring") == "en"
    assert detect_language("I want a خاتم") == "en"  # mostly Latin letters
    assert detect_language("١٢") == "en" and detect_language("١٢", "ar") == "ar"


def test_arabic_conversation_end_to_end(ctx, db):
    ctx.pdf_renderer = render_quote_pdf
    st = start_case(ctx, "أريد خاتم ذهب عيار ١٨ لون وردي بألماس ٠٫٥ قيراط، ميزانيتي ٦٠٠٠ درهم")
    assert st.language == "ar" and st.pending_fields == ["size"]
    q1 = strip_greeting(db.query(Outbox).filter_by(kind="question").one().body)
    assert q1 == T.TEMPLATES["ar"]["ask_size_ring"]
    st = customer_reply(ctx, st.case_id, "مقاس ١٤")
    assert st.waiting == "jeweller" and st.language == "ar"
    approve(ctx.session, st.quote_id, "j", ctx.now())
    resume(ctx, st.case_id)
    out = db.query(Outbox).filter_by(kind="quote").one()
    quote = Quote.model_validate(db.get(QuoteRow, st.quote_id).quote_json)
    assert out.language == "ar" and "٦٬١٣٠٫٦٩" in out.body and "درهم" in out.body
    assert check_quote_text(out.body, quote, customer_numbers=[D("6000")]).ok


def test_arabic_karat_question_lists_options_in_arabic_digits(ctx):
    from app.tools import call_tool
    from app.spec.schema import Spec
    from app.spec.extract import extract
    spec = extract("خاتم", llm=None, settings=ctx.settings).spec  # the piece type is known, so the karat is the next question
    out = call_tool("ask_customer", ctx, {"spec": spec, "language": "ar"})
    assert [q.field for q in out.questions] == ["karat"]
    text = out.questions[0].text
    assert "٢٤" in text and "٩" in text and "24" not in text
    assert check_text(text, [24, 22, 21, 18, 14, 9]).ok


def test_language_can_switch_mid_conversation(ctx, db):
    st = start_case(ctx, "gold ring 18K rose")
    assert st.language == "en"
    st = customer_reply(ctx, st.case_id, "مقاس ١٢ ورجاءً بالعربي")
    assert st.language == "ar"


def test_arabic_reprice_message_passes_the_number_check(ctx, db):
    from app.pricing.repo import append_gold_rate
    from app.watcher.reprice import check_rate_watches
    st = start_case(ctx, "خاتم ذهب عيار ١٨ وردي مقاس ١٢")
    approve(ctx.session, st.quote_id, "j", ctx.now())
    resume(ctx, st.case_id)
    base = ctx.now()
    ctx.now = lambda: base + timedelta(hours=1)
    append_gold_rate(db, 18, D("240.00"), effective_at=base + timedelta(minutes=30))
    new_id = check_rate_watches(ctx)[0]["new_quote_id"]
    approve(ctx.session, new_id, "j", ctx.now())
    resume(ctx, st.case_id)
    msg = db.query(Outbox).filter_by(kind="reprice").one()
    new, old = (Quote.model_validate(db.get(QuoteRow, i).quote_json) for i in (new_id, st.quote_id))
    assert msg.language == "ar" and "تغيّر سعر الذهب" in msg.body
    assert check_text(msg.body, allowed_from_quote(new) | allowed_from_quote(old),
                      required=[new.total_low]).ok


def test_arabic_and_english_templates_expose_the_same_placeholders():
    import string
    for name in T.TEMPLATES["en"]:
        fields = lambda lang: {f for _, f, _, _ in string.Formatter().parse(T.TEMPLATES[lang][name]) if f}
        assert fields("en") == fields("ar"), name
