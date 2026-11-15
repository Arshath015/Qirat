"""Sample data for development, the demo and the eval. NOT real prices: a shop replaces the price book with
its own and enters the gold rate each day (a licensed rate feed can replace the manual entry later).

    python -m app.seed            # seeds the configured database if it is empty
"""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal as D

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.models import GoldRateLog, PriceBook
from app.pricing.repo import append_gold_rate, save_price_book_row
from app.pricing.types import MakingType, PriceBookRow, RowType, StoneRef, StoneUnit

SAMPLE_24K = D("480.00")  # AED per gram, illustrative
KARAT_RATES = {24: SAMPLE_24K, 22: D("440.00"), 21: D("420.00"), 18: D("360.00"), 14: D("280.00"), 9: D("180.00")}

MAKING = [  # id, piece_type, type, value, minimum
    ("pb_mk_ring", "ring", MakingType.PER_GRAM, "35", "180"),
    ("pb_mk_necklace", "necklace", MakingType.PER_GRAM, "28", "300"),
    ("pb_mk_bracelet", "bracelet", MakingType.PER_GRAM, "28", "250"),
    ("pb_mk_bangle", "bangle", MakingType.PER_GRAM, "25", "250"),
    ("pb_mk_earrings", "earrings", MakingType.PERCENT, "15", "150"),
    ("pb_mk_pendant", "pendant", MakingType.PERCENT, "15", "120"),
    ("pb_mk_default", None, MakingType.PERCENT, "14", "150"),
]
STONES = [  # id, type, quality, unit, price
    ("pb_st_dia_vs", "diamond", "VS1-G", StoneUnit.PER_CARAT, "9500"),
    ("pb_st_dia_si", "diamond", "SI1-H", StoneUnit.PER_CARAT, "5200"),
    ("pb_st_dia", "diamond", None, StoneUnit.PER_CARAT, "6500"),
    ("pb_st_ruby", "ruby", None, StoneUnit.PER_CARAT, "1800"),
    ("pb_st_sapphire", "sapphire", None, StoneUnit.PER_CARAT, "1600"),
    ("pb_st_emerald", "emerald", None, StoneUnit.PER_CARAT, "2400"),
    ("pb_st_moissanite", "moissanite", None, StoneUnit.PER_CARAT, "450"),
    ("pb_st_pearl", "pearl", None, StoneUnit.PER_PIECE, "120"),
]
BANDS = {  # piece_type: {size_class: (min_g, max_g)}
    "ring": {"small": ("2.5", "4.0"), "medium": ("4.0", "6.5"), "large": ("6.5", "10.0")},
    "necklace": {"small": ("8", "14"), "medium": ("14", "24"), "large": ("24", "40")},
    "bracelet": {"small": ("8", "14"), "medium": ("14", "22"), "large": ("22", "34")},
    "bangle": {"small": ("15", "22"), "medium": ("22", "32"), "large": ("32", "48")},
    "earrings": {"small": ("2", "4"), "medium": ("4", "7"), "large": ("7", "12")},
    "pendant": {"small": ("1.5", "3"), "medium": ("3", "6"), "large": ("6", "10")},
}
STOCK = [  # sku, piece, karat, colour, weight, making rule, stones [(rate id, count, carat)], en, ar, attrs
    ("SKU-1001", "ring", 18, "rose", "5.250", "pb_mk_ring", [("pb_st_dia_vs", 1, "0.50")],
     "Rose gold solitaire ring", "خاتم سوليتير ذهب وردي", {"setting": "solitaire"}),
    ("SKU-1002", "ring", 18, "white", "4.800", "pb_mk_ring", [("pb_st_dia", 1, "0.30")],
     "White gold diamond ring", "خاتم ألماس ذهب أبيض", {"setting": "prong"}),
    ("SKU-1003", "ring", 18, "yellow", "6.100", "pb_mk_ring", [("pb_st_ruby", 1, "0.80")],
     "Yellow gold ruby ring", "خاتم ياقوت ذهب أصفر", {"setting": "halo"}),
    ("SKU-1004", "ring", 21, "yellow", "7.400", "pb_mk_ring", [],
     "21K yellow gold band", "خاتم ذهب أصفر عيار ٢١", {}),
    ("SKU-1005", "ring", 18, "rose", "4.200", "pb_mk_ring", [("pb_st_dia", 1, "0.25")],
     "Rose gold halo ring", "خاتم هالة ذهب وردي", {"setting": "halo"}),
    ("SKU-1006", "ring", 14, "white", "3.900", "pb_mk_ring", [("pb_st_sapphire", 1, "0.60")],
     "White gold sapphire ring", "خاتم ياقوت أزرق ذهب أبيض", {"setting": "bezel"}),
    ("SKU-2001", "necklace", 22, "yellow", "18.500", "pb_mk_necklace", [],
     "22K yellow gold chain", "سلسلة ذهب أصفر عيار ٢٢", {}),
    ("SKU-2002", "necklace", 18, "white", "9.800", "pb_mk_necklace", [("pb_st_dia", 1, "0.40")],
     "White gold diamond necklace", "عقد ألماس ذهب أبيض", {}),
    ("SKU-3001", "bracelet", 21, "yellow", "16.200", "pb_mk_bracelet", [],
     "21K yellow gold bracelet", "سوار ذهب أصفر عيار ٢١", {}),
    ("SKU-3002", "bangle", 22, "yellow", "26.000", "pb_mk_bangle", [],
     "22K gold bangle", "إسورة ذهب عيار ٢٢", {}),
    ("SKU-4001", "earrings", 18, "rose", "3.400", "pb_mk_earrings", [("pb_st_dia", 2, "0.15")],
     "Rose gold diamond studs", "حلق ألماس ذهب وردي", {}),
    ("SKU-4002", "earrings", 18, "yellow", "5.200", "pb_mk_earrings", [("pb_st_pearl", 2, None)],
     "Yellow gold pearl drops", "أقراط لؤلؤ ذهب أصفر", {}),
    ("SKU-5001", "pendant", 18, "white", "2.600", "pb_mk_pendant", [("pb_st_emerald", 1, "0.45")],
     "White gold emerald pendant", "دلاية زمرد ذهب أبيض", {}),
]


def price_book_rows() -> list[PriceBookRow]:
    R = RowType
    rows = [PriceBookRow(id=i, row_type=R.MAKING_RULE, piece_type=p, metal=None, making_type=t, making_value=D(v),
                         making_min_aed=D(m)) for i, p, t, v, m in MAKING]
    rows += [PriceBookRow(id=i, row_type=R.STONE_RATE, metal=None, stone_type=t, stone_quality=q, stone_unit=u,
                          stone_price_aed=D(p)) for i, t, q, u, p in STONES]
    n = 0
    for piece, by_size in BANDS.items():
        for size, (lo, hi) in by_size.items():
            n += 1
            rows.append(PriceBookRow(id=f"pb_wb_{n:02d}", row_type=R.WEIGHT_BAND, piece_type=piece, size_class=size,
                                     weight_min_g=D(lo), weight_max_g=D(hi)))
    for k, (sku, piece, karat, colour, w, mk, stones, en, ar, attrs) in enumerate(STOCK, start=1):
        rows.append(PriceBookRow(
            id=f"pb_stk_{k:03d}", row_type=R.STOCK_PIECE, sku=sku, piece_type=piece, karat=karat, colour=colour,
            weight_g=D(w), making_rule_id=mk, name_en=en, name_ar=ar, attrs=attrs, stock_qty=1,
            stones=[StoneRef(stone_rate_id=s, count=c, carat_each=D(ct) if ct else None) for s, c, ct in stones]))
    return rows


def seed(session: Session, now: datetime, *, rates: bool = True) -> dict:
    """Idempotent: fills an empty price_book and gold_rate_log, never overwrites existing rows."""
    out = {"price_book": 0, "gold_rates": 0}
    if session.scalar(select(func.count()).select_from(PriceBook)) == 0:
        for r in price_book_rows():
            save_price_book_row(session, r)
            out["price_book"] += 1
    if rates and session.scalar(select(func.count()).select_from(GoldRateLog)) == 0:
        for karat, value in KARAT_RATES.items():
            append_gold_rate(session, karat, value, effective_at=now, source="manual", entered_by="seed",
                             note="sample rate, not real")
            out["gold_rates"] += 1
    session.flush()
    return out


if __name__ == "__main__":
    from app.db.base import Base, make_engine, make_session_factory
    from app.db import models  # noqa: F401
    from app.tools.core import utcnow

    engine = make_engine()
    Base.metadata.create_all(engine)
    with make_session_factory(engine).begin() as s:
        print(seed(s, utcnow()))
