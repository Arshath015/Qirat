"""Tables. Money columns are Numeric (Decimal in Python), never float."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import JSON, Boolean, Date, DateTime, Integer, LargeBinary, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base


class PriceBook(Base):
    __tablename__ = "price_book"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    row_type: Mapped[str] = mapped_column(String(16), index=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    effective_from: Mapped[date | None] = mapped_column(Date)
    effective_to: Mapped[date | None] = mapped_column(Date)
    sku: Mapped[str | None] = mapped_column(String(64), index=True)
    name_en: Mapped[str | None] = mapped_column(String(200))
    name_ar: Mapped[str | None] = mapped_column(String(200))
    piece_type: Mapped[str | None] = mapped_column(String(32))
    metal: Mapped[str | None] = mapped_column(String(16))
    karat: Mapped[int | None] = mapped_column(Integer)
    colour: Mapped[str | None] = mapped_column(String(16))
    weight_g: Mapped[Decimal | None] = mapped_column(Numeric(8, 3))
    weight_min_g: Mapped[Decimal | None] = mapped_column(Numeric(8, 3))
    weight_max_g: Mapped[Decimal | None] = mapped_column(Numeric(8, 3))
    size_class: Mapped[str | None] = mapped_column(String(16))
    stones_json: Mapped[list | None] = mapped_column(JSON)
    attrs_json: Mapped[dict | None] = mapped_column(JSON)
    stock_qty: Mapped[int | None] = mapped_column(Integer)
    image_path: Mapped[str | None] = mapped_column(String(300))
    making_type: Mapped[str | None] = mapped_column(String(16))
    making_value: Mapped[Decimal | None] = mapped_column(Numeric(12, 4))
    making_min_aed: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    stone_type: Mapped[str | None] = mapped_column(String(32))
    stone_quality: Mapped[str | None] = mapped_column(String(32))
    stone_unit: Mapped[str | None] = mapped_column(String(16))
    stone_price_aed: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    making_rule_id: Mapped[str | None] = mapped_column(String(32))
    making_override_aed: Mapped[Decimal | None] = mapped_column(Numeric(12, 2))
    updated_at: Mapped[datetime | None] = mapped_column(DateTime)
    updated_by: Mapped[str | None] = mapped_column(String(64))


class GoldRateLog(Base):
    """Append-only. A correction is a new row, never an edit."""

    __tablename__ = "gold_rate_log"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    karat: Mapped[int] = mapped_column(Integer, index=True)
    rate_aed_per_g: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    source: Mapped[str] = mapped_column(String(32), default="manual")
    entered_by: Mapped[str | None] = mapped_column(String(64))
    effective_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    created_at: Mapped[datetime | None] = mapped_column(DateTime)
    note: Mapped[str | None] = mapped_column(Text)


class NumberCheckLog(Base):
    """One row per outgoing message/PDF checked. ok=False rows are blocked sends."""

    __tablename__ = "number_check_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    ts: Mapped[datetime] = mapped_column(DateTime)
    target: Mapped[str] = mapped_column(String(16))  # message | pdf
    target_ref: Mapped[str | None] = mapped_column(String(64), index=True)  # quote id etc.
    ok: Mapped[bool] = mapped_column(Boolean, index=True)
    mismatches_json: Mapped[list | None] = mapped_column(JSON)
    missing_json: Mapped[list | None] = mapped_column(JSON)
    excerpt: Mapped[str | None] = mapped_column(Text)


class Customer(Base):
    __tablename__ = "customers"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    name: Mapped[str | None] = mapped_column(String(120))
    phone: Mapped[str | None] = mapped_column(String(32))  # personal data: purged after retention
    phone_expires_at: Mapped[datetime | None] = mapped_column(DateTime)
    consent_at: Mapped[datetime | None] = mapped_column(DateTime)
    language: Mapped[str] = mapped_column(String(4), default="en")
    profile_json: Mapped[dict | None] = mapped_column(JSON)  # ring size, taste, summary
    created_at: Mapped[datetime] = mapped_column(DateTime)


class Case(Base):
    """One customer request, start to finish. state_json holds the planner's working state."""

    __tablename__ = "cases"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    customer_id: Mapped[str | None] = mapped_column(String(32), index=True)
    access_token: Mapped[str | None] = mapped_column(String(64))  # the customer's key to this case
    language: Mapped[str] = mapped_column(String(4), default="en")
    status: Mapped[str] = mapped_column(String(24), default="open", index=True)
    spec_json: Mapped[dict | None] = mapped_column(JSON)
    state_json: Mapped[dict | None] = mapped_column(JSON)
    photos_json: Mapped[list | None] = mapped_column(JSON)  # [{path, expires_at}]
    created_at: Mapped[datetime] = mapped_column(DateTime)
    updated_at: Mapped[datetime] = mapped_column(DateTime)


class QuoteRow(Base):
    __tablename__ = "quotes"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # Q-2026-0001
    case_id: Mapped[str] = mapped_column(String(32), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    kind: Mapped[str] = mapped_column(String(8))  # exact | range
    status: Mapped[str] = mapped_column(String(24), default="draft", index=True)
    quote_json: Mapped[dict] = mapped_column(JSON)
    spec_json: Mapped[dict | None] = mapped_column(JSON)  # snapshot used for pricing
    request_json: Mapped[dict | None] = mapped_column(JSON)  # PriceRequest, for re-pricing
    flags_json: Mapped[list | None] = mapped_column(JSON)
    preview_json: Mapped[dict | None] = mapped_column(JSON)
    supersedes: Mapped[str | None] = mapped_column(String(32))
    approved_by: Mapped[str | None] = mapped_column(String(64))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime)
    rejected_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime)


class QuoteBundle(Base):
    """A custom quote and a stock-piece quote prepared together for one case. The jeweller decides them together (approve one,
    both or neither) and the customer receives whichever were approved. Quotes keep their own rows; this ties them."""

    __tablename__ = "quote_bundles"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # B-2026-0001
    case_id: Mapped[str] = mapped_column(String(32), index=True)
    custom_quote_id: Mapped[str] = mapped_column(String(32))
    stock_quote_id: Mapped[str] = mapped_column(String(32))
    stock_sku: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(12), default="pending")  # pending | decided
    decided_by: Mapped[str | None] = mapped_column(String(64))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime)
    created_at: Mapped[datetime] = mapped_column(DateTime)


class Outbox(Base):
    """Everything sent to a customer (chat now, WhatsApp later). The chat UI reads from here."""

    __tablename__ = "outbox"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    case_id: Mapped[str] = mapped_column(String(32), index=True)
    quote_id: Mapped[str | None] = mapped_column(String(32))
    channel: Mapped[str] = mapped_column(String(16), default="chat")
    kind: Mapped[str] = mapped_column(String(16))  # quote | reprice | reminder | question
    language: Mapped[str] = mapped_column(String(4))
    body: Mapped[str] = mapped_column(Text)
    pdf_path: Mapped[str | None] = mapped_column(String(300))
    sent_at: Mapped[datetime] = mapped_column(DateTime)


class JobTicket(Base):
    __tablename__ = "job_tickets"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # JT-2026-0001
    case_id: Mapped[str] = mapped_column(String(32), index=True)
    quote_id: Mapped[str] = mapped_column(String(32), index=True)
    status: Mapped[str] = mapped_column(String(16), default="open")
    spec_json: Mapped[dict] = mapped_column(JSON)
    reference_images_json: Mapped[list | None] = mapped_column(JSON)
    target_weight_g: Mapped[Decimal | None] = mapped_column(Numeric(8, 3))
    drawing_path: Mapped[str | None] = mapped_column(String(300))  # optional CAD drawing hook
    notes: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime)


class Reminder(Base):
    __tablename__ = "reminders"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    case_id: Mapped[str] = mapped_column(String(32), index=True)
    quote_id: Mapped[str | None] = mapped_column(String(32))
    kind: Mapped[str] = mapped_column(String(16), default="follow_up")
    due_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    draft_body: Mapped[str | None] = mapped_column(Text)  # follow-up text, drafted for the jeweller to send
    status: Mapped[str] = mapped_column(String(12), default="pending")  # pending | due | sent | dismissed | cancelled
    done_at: Mapped[datetime | None] = mapped_column(DateTime)


class RateWatch(Base):
    """Re-price a quote when its karat's gold rate moves more than threshold_pct from the baseline."""

    __tablename__ = "rate_watches"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    quote_id: Mapped[str] = mapped_column(String(32), index=True)
    case_id: Mapped[str] = mapped_column(String(32))
    karat: Mapped[int] = mapped_column(Integer)
    baseline_rate_id: Mapped[str] = mapped_column(String(32))
    baseline_rate: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    threshold_pct: Mapped[Decimal] = mapped_column(Numeric(6, 2))
    status: Mapped[str] = mapped_column(String(12), default="active")  # active | triggered | cancelled
    created_at: Mapped[datetime] = mapped_column(DateTime)


class Inbox(Base):
    """Inbound customer messages (the outbound side is `outbox`)."""

    __tablename__ = "inbox"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    case_id: Mapped[str] = mapped_column(String(32), index=True)
    body: Mapped[str] = mapped_column(Text)
    image_path: Mapped[str | None] = mapped_column(String(300))
    language: Mapped[str] = mapped_column(String(4), default="en")
    ts: Mapped[datetime] = mapped_column(DateTime)


class AuditLog(Base):
    """One row per planner step: which tool, who chose it, input, output, confidence."""

    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    case_id: Mapped[str] = mapped_column(String(32), index=True)
    step_no: Mapped[int] = mapped_column(Integer)
    ts: Mapped[datetime] = mapped_column(DateTime)
    tool: Mapped[str] = mapped_column(String(32), index=True)  # a tool, or wait_customer / wait_jeweller / finish
    decided_by: Mapped[str] = mapped_column(String(12))  # llm | policy | fallback
    reason: Mapped[str | None] = mapped_column(Text)
    input_json: Mapped[dict | list | None] = mapped_column(JSON)
    output_json: Mapped[dict | list | None] = mapped_column(JSON)
    confidence: Mapped[float | None] = mapped_column()
    latency_ms: Mapped[float | None] = mapped_column()
    error: Mapped[str | None] = mapped_column(Text)


class MediaFile(Base):
    """Hosting only: a copy of an uploaded photo or generated file, so every instance can serve it."""

    __tablename__ = "media_file"
    name: Mapped[str] = mapped_column(String(300), primary_key=True)
    data: Mapped[bytes] = mapped_column(LargeBinary)
