import os

# Hermetic tests: never read the developer's real LLM settings or make a network call.
os.environ["QIRAT_LLM_PROVIDER"] = "fake"
os.environ["QIRAT_PLANNER_USE_LLM"] = "false"
# The stock-or-custom question is off in the existing tests (they cover the single-quote path); its own tests switch it on.
os.environ["QIRAT_STOCK_CHOICE_ENABLED"] = "false"
# Likewise the read-back before a quote: existing tests go straight from the last answer to the quote; its own tests switch it on.
os.environ["QIRAT_CONFIRM_BEFORE_QUOTE_ENABLED"] = "false"

from datetime import datetime
from decimal import Decimal as D

import pytest

from app.pricing.types import GoldRateRow, MakingType, PriceBookRow, RowType, StoneRef, StoneUnit

NOW = datetime(2026, 11, 15, 12, 0, 0)  # naive UTC everywhere


def rate(i, karat, value, at=datetime(2026, 11, 15, 9, 0, 0)):
    return GoldRateRow(id=f"gr_{i:06d}", karat=karat, rate_aed_per_g=D(value), effective_at=at)


@pytest.fixture
def now():
    return NOW


@pytest.fixture
def rates():
    return [rate(1, 24, "300.00"), rate(2, 22, "275.00"), rate(3, 21, "262.50"),
            rate(4, 18, "225.00"), rate(5, 14, "175.00"), rate(6, 9, "112.50")]


@pytest.fixture
def book():
    R = RowType
    return [
        PriceBookRow(id="pb_mk_ring", row_type=R.MAKING_RULE, piece_type="ring",
                     making_type=MakingType.PER_GRAM, making_value=D("30"), making_min_aed=D("150")),
        PriceBookRow(id="pb_mk_default", row_type=R.MAKING_RULE,
                     making_type=MakingType.PERCENT, making_value=D("12"), making_min_aed=D("100")),
        PriceBookRow(id="pb_st_dia_vs", row_type=R.STONE_RATE, stone_type="diamond", stone_quality="VS1-G",
                     stone_unit=StoneUnit.PER_CARAT, stone_price_aed=D("9000")),
        PriceBookRow(id="pb_st_dia", row_type=R.STONE_RATE, stone_type="diamond",
                     stone_unit=StoneUnit.PER_CARAT, stone_price_aed=D("6000")),
        PriceBookRow(id="pb_st_ruby", row_type=R.STONE_RATE, stone_type="ruby",
                     stone_unit=StoneUnit.PER_PIECE, stone_price_aed=D("250")),
        PriceBookRow(id="pb_wb_ring_m", row_type=R.WEIGHT_BAND, piece_type="ring", size_class="medium",
                     weight_min_g=D("4.0"), weight_max_g=D("6.0")),
        PriceBookRow(id="pb_wb_brace_m", row_type=R.WEIGHT_BAND, piece_type="bracelet", size_class="medium",
                     weight_min_g=D("10.0"), weight_max_g=D("12.0")),
        PriceBookRow(id="pb_stk_001", row_type=R.STOCK_PIECE, sku="SKU-001", piece_type="ring", karat=18,
                     colour="rose", name_en="Rose gold solitaire ring", name_ar="خاتم سوليتير ذهب وردي",
                     attrs={"setting": "solitaire"}, stock_qty=1,
                     weight_g=D("5.250"), making_rule_id="pb_mk_ring",
                     stones=[StoneRef(stone_rate_id="pb_st_dia_vs", count=1, carat_each=D("0.5"))]),
        PriceBookRow(id="pb_stk_003", row_type=R.STOCK_PIECE, sku="SKU-003", piece_type="ring", karat=18,
                     colour="white", name_en="White gold diamond ring", weight_g=D("4.500"),
                     making_rule_id="pb_mk_ring", stock_qty=2,
                     stones=[StoneRef(stone_rate_id="pb_st_dia", count=1, carat_each=D("0.3"))]),
        PriceBookRow(id="pb_stk_004", row_type=R.STOCK_PIECE, sku="SKU-004", piece_type="ring", karat=14,
                     colour="yellow", name_en="Yellow gold ruby ring", weight_g=D("3.800"),
                     making_rule_id="pb_mk_ring", stock_qty=1,
                     stones=[StoneRef(stone_rate_id="pb_st_ruby", count=1)]),
        PriceBookRow(id="pb_stk_002", row_type=R.STOCK_PIECE, sku="SKU-002", piece_type="necklace", karat=22,
                     colour="yellow", stock_qty=1,
                     weight_g=D("20.000"), making_override_aed=D("500")),
    ]


@pytest.fixture
def db(book, rates):
    from app.db import models  # noqa: F401
    from app.db.base import Base, make_engine, make_session_factory
    from app.pricing.repo import append_gold_rate, save_price_book_row
    engine = make_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with make_session_factory(engine)() as s:
        for r in book:
            save_price_book_row(s, r)
        for r in rates:
            append_gold_rate(s, r.karat, r.rate_aed_per_g, effective_at=r.effective_at)
        s.flush()
        yield s


@pytest.fixture
def ctx(db, now, tmp_path):
    from app.config import Settings
    from app.tools.core import ToolContext
    return ToolContext(session=db, settings=Settings(), llm=None, now=lambda: now, media_dir=tmp_path)
