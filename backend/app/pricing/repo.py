"""Loads price_book / gold_rate_log rows from the database into the engine's pure models,
and appends new gold rates (the log is append-only)."""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import GoldRateLog, PriceBook

from .types import GoldRateRow, PriceBookRow, StoneRef

_PB_FIELDS = [c for c in PriceBookRow.model_fields if c not in ("stones", "attrs")]


def load_price_book(session: Session) -> list[PriceBookRow]:
    out = []
    for r in session.scalars(select(PriceBook)):
        data = {f: getattr(r, f) for f in _PB_FIELDS}
        data["stones"] = [StoneRef(**s) for s in (r.stones_json or [])]
        data["attrs"] = r.attrs_json or {}
        out.append(PriceBookRow(**data))
    return out


def save_price_book_row(session: Session, row: PriceBookRow) -> None:
    data = row.model_dump(exclude={"stones", "attrs"})
    data["attrs_json"] = row.attrs or None
    data["row_type"] = row.row_type.value
    for k in ("making_type", "stone_unit"):
        if data[k] is not None:
            data[k] = data[k].value if hasattr(data[k], "value") else data[k]
    data["stones_json"] = [s.model_dump(mode="json") for s in row.stones] or None
    session.merge(PriceBook(**data))


def load_gold_rates(session: Session) -> list[GoldRateRow]:
    return [GoldRateRow.model_validate(r, from_attributes=True) for r in session.scalars(select(GoldRateLog))]


def append_gold_rate(session: Session, karat: int, rate: Decimal, *, effective_at: datetime | None = None,
                     source: str = "manual", entered_by: str | None = None, note: str | None = None) -> GoldRateRow:
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    n = len(session.scalars(select(GoldRateLog.id)).all()) + 1
    row = GoldRateLog(id=f"gr_{n:06d}", karat=karat, rate_aed_per_g=rate, source=source, entered_by=entered_by,
                      effective_at=effective_at or now, created_at=now, note=note)
    session.add(row)
    session.flush()
    return GoldRateRow.model_validate(row, from_attributes=True)
