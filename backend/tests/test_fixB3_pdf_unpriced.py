"""F1-4: the customer's PDF says that small side stones are not included in the price, as the console does."""
import json
from pathlib import Path

from pypdf import PdfReader

from app.approval.service import approve
from app.db.models import Outbox, QuoteRow
from app.docs.quote_pdf import render_quote_pdf
from app.llm.fake import FakeLLM
from app.numcheck.check import check_quote_text
from app.planner.loop import customer_reply, resume, start_case
from app.pricing.types import Quote
from tests.test_photo import YELLOW, png, ring_image

FIRST = "Like this ring, 18K rose gold size 7, a diamond centre stone about 0.5 carat"


def pdf_text(path):
    return "\n".join(p.extract_text() or "" for p in PdfReader(path).pages)


def sent_pdf(ctx, db, tmp_path, with_photo=True):
    ctx.pdf_renderer = render_quote_pdf
    p = tmp_path / "halo.png"
    p.write_bytes(png(ring_image(YELLOW, stones=12)))
    ctx.llm = FakeLLM(lambda s, u: json.dumps({"text": json.loads(u)["draft"]}) if '"draft"' in u else json.dumps(
        {"piece_type": "ring", "stones": [{"type": "diamond", "count": 1, "role": "center", "carat_each": "0.5"}]}))
    st = start_case(ctx, FIRST, image_path=str(p) if with_photo else None)
    for _ in range(6):
        if st.quote_id:
            break
        st = customer_reply(ctx, st.case_id, "yes, diamond. no budget")
    approve(ctx.session, st.quote_id, "j", ctx.now())
    resume(ctx, st.case_id)
    row = db.get(QuoteRow, st.quote_id)
    return row, db.query(Outbox).filter_by(kind="quote").one().pdf_path


def test_the_pdf_says_the_unpriced_stones_are_not_included(ctx, db, tmp_path):
    row, path = sent_pdf(ctx, db, tmp_path)
    assert "photo_side_stones_unpriced" in (row.flags_json or [])
    text = pdf_text(path)
    assert "not included in this price" in text and "jeweller will confirm their type and size" in text
    assert check_quote_text(text, Quote.model_validate(row.quote_json)).ok  # no stray number added by the note


def test_a_pdf_without_unpriced_stones_has_no_such_note(ctx, db, tmp_path):
    ctx.pdf_renderer = render_quote_pdf
    st = start_case(ctx, "18K rose gold ring size 12")
    approve(ctx.session, st.quote_id, "j", ctx.now())
    resume(ctx, st.case_id)
    assert "not included in this price" not in pdf_text(db.query(Outbox).filter_by(kind="quote").one().pdf_path)


def test_the_arabic_pdf_carries_the_note_too(ctx, db, tmp_path):
    row, _ = sent_pdf(ctx, db, tmp_path)
    path, text = render_quote_pdf(ctx, row, Quote.model_validate(row.quote_json), "ar")
    assert Path(path).is_file()
    assert "غير مشمولة" in text or "not included in this price" in text  # Arabic, or English when no Arabic font exists
