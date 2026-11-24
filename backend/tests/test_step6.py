import json
from datetime import datetime, timedelta
from decimal import Decimal as D
from pathlib import Path

import pytest
from pypdf import PdfReader

from app.approval.service import approve
from app.db.models import (
    AuditLog, Case, Customer, Inbox, JobTicket, NumberCheckLog, Outbox, QuoteRow, RateWatch, Reminder,
)
from app.docs import quote_pdf
from app.docs.quote_pdf import LABELS, find_font, render_quote_pdf
from app.maintenance import run_maintenance
from app.messages.templates import template_has_digits
from app.numcheck.check import check_quote_text, check_text, allowed_from_quote
from app.planner.loop import resume, start_case
from app.pricing.repo import append_gold_rate
from app.pricing.types import Quote
from app.privacy.retention import purge_expired, redact_phones
from app.tools import call_tool
from app.watcher.reprice import accept_quote, check_rate_watches, process_reminders, send_reminder

TEXT = "18K rose gold ring with a 0.5 carat diamond size 12"


def sent_case(ctx, text=TEXT):
    st = start_case(ctx, text)
    approve(ctx.session, st.quote_id, "jeweller", ctx.now())
    return resume(ctx, st.case_id)


def move_rate(ctx, karat, value, minutes=30):
    ctx.now = (lambda base=ctx.now(): base + timedelta(minutes=minutes))
    return append_gold_rate(ctx.session, karat, D(value), effective_at=ctx.now() - timedelta(minutes=1))


# ------------------------------------------------------------------ PDF
def pdf_text(path: str) -> str:
    return "\n".join(p.extract_text() or "" for p in PdfReader(path).pages)


def test_english_pdf_is_sent_and_every_number_in_the_real_file_is_checked(ctx, db):
    ctx.pdf_renderer = render_quote_pdf
    st = sent_case(ctx)
    out = db.query(Outbox).filter_by(kind="quote").one()
    assert out.pdf_path and Path(out.pdf_path).is_file() and out.pdf_path.endswith(".pdf")
    quote = Quote.model_validate(db.get(QuoteRow, st.quote_id).quote_json)
    text = pdf_text(out.pdf_path)
    assert "6,130.69" in text and "Quotation" in text
    assert check_quote_text(text, quote).ok, check_quote_text(text, quote)
    assert db.query(NumberCheckLog).filter_by(target="pdf", ok=True).count() == 1


def test_range_pdf_shows_both_ends_and_the_estimate_notice(ctx, db):
    ctx.pdf_renderer = render_quote_pdf
    st = start_case(ctx, "22K yellow gold bracelet 18 cm")
    approve(ctx.session, st.quote_id, "j", ctx.now())
    resume(ctx, st.case_id)
    text = pdf_text(db.query(Outbox).filter_by(kind="quote").one().pdf_path)
    q = Quote.model_validate(db.get(QuoteRow, st.quote_id).quote_json)
    assert q.kind.value == "range" and "estimate" in text.lower()
    assert check_quote_text(text, q).ok


def test_arabic_pdf_text_passes_number_check_or_falls_back_to_english(ctx, db):
    row = db.get(QuoteRow, start_case(ctx, TEXT).quote_id)
    quote = Quote.model_validate(row.quote_json)
    path, text = render_quote_pdf(ctx, row, quote, "ar")
    assert Path(path).is_file()
    assert check_quote_text(text, quote).ok
    if find_font(None):
        assert "عرض" in text  # Arabic version was produced


def test_without_an_arabic_font_the_pdf_falls_back_to_english(ctx, db, monkeypatch):
    monkeypatch.setattr(quote_pdf, "_FONT_CANDIDATES", [])
    row = db.get(QuoteRow, start_case(ctx, TEXT).quote_id)
    quote = Quote.model_validate(row.quote_json)
    _, text = render_quote_pdf(ctx, row, quote, "ar")
    assert "Quotation" in text and check_quote_text(text, quote).ok


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_pdf_labels_contain_no_digits(lang):
    assert not [k for k, v in LABELS[lang].items() if template_has_digits(v)]


# ------------------------------------------------------------------ re-price on gold movement
def test_rate_move_past_threshold_reprices_and_drafts_an_update_for_approval(ctx, db):
    ctx.pdf_renderer = render_quote_pdf
    st = sent_case(ctx)
    old_id = st.quote_id
    assert db.query(RateWatch).filter_by(status="active").count() == 1
    move_rate(ctx, 18, "240.00")  # 225 -> 240 = +6.67% (threshold 1%)
    drafted = check_rate_watches(ctx)
    assert len(drafted) == 1 and drafted[0]["quote_id"] == old_id
    new_id = drafted[0]["new_quote_id"]
    old, new = db.get(QuoteRow, old_id), db.get(QuoteRow, new_id)
    assert old.status == "superseded" and new.status == "pending_approval" and new.supersedes == old_id
    assert any(f.startswith("repriced") for f in new.flags_json)
    assert db.query(Outbox).filter_by(kind="reprice").count() == 0  # a draft: nothing sent without approval
    assert db.query(RateWatch).filter_by(status="triggered").count() == 1
    assert db.get(Case, st.case_id).status == "waiting_jeweller"

    approve(ctx.session, new_id, "jeweller", ctx.now())
    resume(ctx, st.case_id)
    msg = db.query(Outbox).filter_by(kind="reprice").one()
    nq, oq = (Quote.model_validate(r.quote_json) for r in (new, old))
    assert nq.total_low > oq.total_low
    assert f"{nq.total_low:,.2f}" in msg.body and f"{oq.total_low:,.2f}" in msg.body  # new and previous totals
    assert check_text(msg.body, allowed_from_quote(nq) | allowed_from_quote(oq)).ok
    assert msg.pdf_path and Path(msg.pdf_path).is_file()
    assert db.query(JobTicket).count() == 0  # still no order: the customer has not accepted the updated quote
    active = db.query(RateWatch).filter_by(status="active").one()
    assert active.quote_id == new_id and active.baseline_rate == D("240.00")  # watching the new baseline
    accept_quote(ctx, st.case_id)
    resume(ctx, st.case_id)
    assert db.query(JobTicket).count() == 1 and db.query(JobTicket).one().quote_id == new_id  # the workshop job, for the updated quote


def test_small_rate_move_does_not_reprice(ctx, db):
    sent_case(ctx)
    move_rate(ctx, 18, "226.25")  # +0.56%
    assert check_rate_watches(ctx) == []
    assert db.query(QuoteRow).filter_by(status="sent").count() == 1


def test_other_karat_moving_does_not_matter(ctx, db):
    sent_case(ctx)
    move_rate(ctx, 22, "500.00")
    assert check_rate_watches(ctx) == []


def test_threshold_is_configurable_per_watch_and_in_settings(ctx, db):
    st = sent_case(ctx)
    w = db.query(RateWatch).one()
    assert w.threshold_pct == D("1.0")  # from settings
    w.threshold_pct = D("10")
    move_rate(ctx, 18, "240.00")  # +6.67% < 10%
    assert check_rate_watches(ctx) == []
    w.threshold_pct = D("5")
    assert len(check_rate_watches(ctx)) == 1
    assert st.case_id


def test_downward_moves_reprice_too(ctx, db):
    sent_case(ctx)
    move_rate(ctx, 18, "210.00")
    new = db.get(QuoteRow, check_rate_watches(ctx)[0]["new_quote_id"])
    assert new.status == "pending_approval"


def test_accepted_quote_is_no_longer_repriced_or_chased(ctx, db):
    st = sent_case(ctx)
    accept_quote(ctx, st.case_id)
    assert db.get(QuoteRow, st.quote_id).status == "accepted"
    assert db.query(RateWatch).filter_by(status="active").count() == 0
    move_rate(ctx, 18, "300.00")
    assert check_rate_watches(ctx) == []
    ctx.now = lambda: datetime(2026, 11, 30)
    assert process_reminders(ctx) == [] and db.query(Reminder).filter_by(status="cancelled").count() == 1


def test_accept_requires_a_sent_quote(ctx, db):
    st = start_case(ctx, TEXT)
    with pytest.raises(ValueError):
        accept_quote(ctx, st.case_id)


def test_reprice_skipped_when_the_new_rate_cannot_be_used(ctx, db):
    sent_case(ctx)
    ctx.settings = ctx.settings.model_copy(update={"max_rate_age_hours": 0.001})
    move_rate(ctx, 18, "240.00", minutes=600)  # rate row is now far older than the limit
    out = check_rate_watches(ctx)
    assert out and "skipped" in out[0] and db.query(QuoteRow).filter_by(status="sent").count() == 1


# ------------------------------------------------------------------ reminders
def test_follow_up_reminder_becomes_a_draft_for_the_jeweller(ctx, db):
    sent_case(ctx)
    assert process_reminders(ctx) == []  # not due yet
    ctx.now = lambda: datetime(2026, 11, 18, 13, 0)
    due = process_reminders(ctx)
    assert len(due) == 1
    r = db.query(Reminder).one()
    assert r.status == "due" and "Q-2026-0001" in r.draft_body
    assert db.query(Outbox).filter_by(kind="reminder").count() == 0  # drafted, not sent
    body = send_reminder(ctx, r.id, "jeweller")
    assert body == r.draft_body and db.query(Outbox).filter_by(kind="reminder").count() == 1
    with pytest.raises(ValueError):
        send_reminder(ctx, r.id, "jeweller")  # only once


# ------------------------------------------------------------------ retention
def test_phone_and_photo_are_purged_after_the_retention_period(ctx, db, tmp_path):
    upload = tmp_path / "uploads" / "a.png"
    upload.parent.mkdir()
    upload.write_bytes(b"\x89PNG")
    now = ctx.now()
    db.add(Customer(id="CU-1", phone="+971501234567", consent_at=now, phone_expires_at=now + timedelta(days=30),
                    created_at=now))
    st = start_case(ctx, "18K rose gold ring size 12, call me on 050 123 4567", image_path=str(upload),
                    customer_id="CU-1")
    preview = Path(db.get(QuoteRow, st.quote_id).preview_json["image_path"])
    assert preview.is_file()
    assert purge_expired(ctx)["photos"] == 0 and upload.is_file()  # nothing is purged early

    ctx.now = lambda: now + timedelta(days=31)
    summary = purge_expired(ctx)
    assert summary["photos"] == 1 and summary["previews"] == 1 and summary["phones"] == 1
    assert not upload.exists() and not preview.exists()
    assert db.get(Customer, "CU-1").phone is None
    assert db.query(Inbox).one().body.endswith("call me on [removed]")
    assert str(upload) not in json.dumps(db.get(Case, st.case_id).state_json)
    assert db.get(Case, st.case_id).photos_json is None
    audit_text = json.dumps([a.input_json for a in db.query(AuditLog)])
    assert "050 123 4567" not in audit_text and "[removed]" in audit_text
    assert db.get(QuoteRow, st.quote_id).quote_json["total_low"]  # business records stay


def test_retention_period_is_configurable(ctx, db, tmp_path):
    upload = tmp_path / "b.png"
    upload.write_bytes(b"x")
    ctx.settings = ctx.settings.model_copy(update={"retention_days": 2})
    now = ctx.now()
    start_case(ctx, TEXT, image_path=str(upload))
    ctx.now = lambda: now + timedelta(days=1)
    purge_expired(ctx)
    assert upload.exists()
    ctx.now = lambda: now + timedelta(days=3)
    purge_expired(ctx)
    assert not upload.exists()


def test_job_ticket_keeps_the_job_but_loses_the_photo(ctx, db, tmp_path):
    upload = tmp_path / "c.png"
    upload.write_bytes(b"x")
    now = ctx.now()
    st = start_case(ctx, TEXT, image_path=str(upload))
    approve(ctx.session, st.quote_id, "j", ctx.now())
    resume(ctx, st.case_id)
    accept_quote(ctx, st.case_id)  # the order (and its job) opens when the customer accepts
    resume(ctx, st.case_id)
    assert db.query(JobTicket).one().reference_images_json == [upload.as_posix()]
    ctx.now = lambda: now + timedelta(days=31)
    purge_expired(ctx)
    t = db.query(JobTicket).one()
    assert t.reference_images_json == [] and "removed after the retention period" in t.notes
    assert t.spec_json["karat"]["value"] == 18


def test_redact_phones_leaves_amounts_and_ids_alone():
    text = "AED 6,000 and 1,102.50 to 1,606.50 for SKU-1001 (Q-2026-0001) weight 5.250 g, call +971 50 123 4567"
    out = redact_phones(text)
    assert out.startswith("AED 6,000 and 1,102.50 to 1,606.50 for SKU-1001 (Q-2026-0001) weight 5.250 g")
    assert out.endswith("call [removed]")
    assert redact_phones("0501234567") == "[removed]" and redact_phones("00971501234567") == "[removed]"


def test_run_maintenance_does_everything_in_one_pass(ctx, db):
    sent_case(ctx)
    move_rate(ctx, 18, "240.00")
    out = run_maintenance(ctx)
    assert len(out["repriced"]) == 1 and set(out["purged"]) >= {"photos", "phones"}
