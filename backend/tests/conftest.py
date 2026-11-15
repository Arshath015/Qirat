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
                     weight_g=D("5.250"), making_rule_id="pb_mk_ring",
                     stones=[StoneRef(stone_rate_id="pb_st_dia_vs", count=1, carat_each=D("0.5"))]),
        PriceBookRow(id="pb_stk_002", row_type=R.STOCK_PIECE, sku="SKU-002", piece_type="necklace", karat=22,
                     weight_g=D("20.000"), making_override_aed=D("500")),
    ]
