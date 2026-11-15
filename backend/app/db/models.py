"""Tables. Money columns are Numeric (Decimal in Python), never float."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import JSON, Boolean, Date, DateTime, Integer, Numeric, String, Text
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
