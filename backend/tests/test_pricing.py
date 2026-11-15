"""Hand-computed quotes. Every expected number below was worked out on paper first."""
from datetime import date, datetime, timedelta
from decimal import Decimal as D

import pytest

from app.pricing.engine import OVERRIDE_SOURCE_ID, VAT_SOURCE_ID, current_rate, money, price
from app.pricing.types import (
    LineCode, MissingInputError, MissingPriceBookRowError, MissingRateError, PriceRequest,
    QuoteKind, StaleRateError, StoneRequest,
)
from tests.conftest import rate


def test_stock_piece_exact(book, rates, now):
    # metal 5.250 x 225 = 1181.25; making 5.25 x 30 = 157.50; stone 0.5ct x 9000 = 4500.00
    # subtotal 5838.75; VAT 5% = 291.9375 -> 291.94; total 6130.69
    q = price(PriceRequest(sku="SKU-001"), book, rates, now)
    assert q.kind is QuoteKind.EXACT
    assert (q.subtotal_low, q.subtotal_high) == (D("5838.75"), D("5838.75"))
    assert q.total_low == q.total_high == D("6130.69")
    by = {l.code: l for l in q.lines}
    assert by[LineCode.METAL].low == D("1181.25")
    assert by[LineCode.MAKING].low == D("157.50")
    assert by[LineCode.STONE].low == D("4500.00")
    assert by[LineCode.VAT].low == D("291.94")


def test_stock_piece_per_sku_making_override(book, rates, now):
    # metal 20 x 275 = 5500; making override 500; subtotal 6000; VAT 300; total 6300
    q = price(PriceRequest(sku="SKU-002"), book, rates, now)
    assert q.total_low == q.total_high == D("6300.00")
    making = next(l for l in q.lines if l.code is LineCode.MAKING)
    assert making.source_ids == ["pb_stk_002"]


def test_custom_range_applies_making_floor(book, rates, now):
    # 18K ring, medium band 4-6g. Metal 900.00-1350.00. Making 30/g = 120 (floor 150) .. 180.
    # subtotal 1050.00-1530.00; VAT 52.50-76.50; total 1102.50-1606.50
    q = price(PriceRequest(karat=18, piece_type="ring"), book, rates, now)
    assert q.kind is QuoteKind.RANGE
    assert (q.weight_low_g, q.weight_high_g) == (D("4.0"), D("6.0"))
    assert (q.total_low, q.total_high) == (D("1102.50"), D("1606.50"))
    assert q.assumptions  # says the weight is an estimate


def test_custom_confirmed_weight_becomes_exact_with_stone(book, rates, now):
    # 5.0g x 225 = 1125.00; making 150.00 (exactly 5 x 30); diamond VS1-G 0.3ct x 9000 = 2700.00
    # subtotal 3975.00; VAT 198.75; total 4173.75
    req = PriceRequest(karat=18, piece_type="ring", confirmed_weight_g=D("5.0"),
                       stones=[StoneRequest(type="diamond", quality="VS1-G", carat_each=D("0.3"))])
    q = price(req, book, rates, now)
    assert q.kind is QuoteKind.EXACT
    assert q.total_low == q.total_high == D("4173.75")


def test_percent_making_rule_range(book, rates, now):
    # 14K bracelet 10-12g: metal 1750.00-2100.00; making 12% = 210.00-252.00 (floor 100 not hit)
    # subtotal 1960.00-2352.00; VAT 98.00-117.60; total 2058.00-2469.60
    q = price(PriceRequest(karat=14, piece_type="bracelet"), book, rates, now)
    assert (q.total_low, q.total_high) == (D("2058.00"), D("2469.60"))


def test_per_piece_stone_without_quality(book, rates, now):
    # 1125.00 + 150.00 + 3 rubies x 250 = 750.00 = 2025.00; VAT 101.25; total 2126.25
    req = PriceRequest(karat=18, piece_type="ring", confirmed_weight_g=D("5.0"),
                       stones=[StoneRequest(type="ruby", count=3)])
    assert price(req, book, rates, now).total_low == D("2126.25")


def test_stone_quality_falls_back_to_generic_rate(book, rates, now):
    # diamond with unlisted quality uses the generic 6000/ct row, not the VS1-G one
    req = PriceRequest(karat=18, piece_type="ring", confirmed_weight_g=D("5.0"),
                       stones=[StoneRequest(type="diamond", quality="SI2-J", carat_each=D("0.5"))])
    stone = next(l for l in price(req, book, rates, now).lines if l.code is LineCode.STONE)
    assert stone.low == D("3000.00") and stone.source_ids == ["pb_st_dia"]


def test_jeweller_making_override_is_labelled(book, rates, now):
    req = PriceRequest(karat=18, piece_type="ring", confirmed_weight_g=D("5.0"), making_override_aed=D("400"))
    making = next(l for l in price(req, book, rates, now).lines if l.code is LineCode.MAKING)
    assert making.low == D("400.00") and making.source_ids == [OVERRIDE_SOURCE_ID]


def test_every_line_has_a_resolvable_source_id(book, rates, now):
    valid = {r.id for r in book} | {r.id for r in rates} | {OVERRIDE_SOURCE_ID, VAT_SOURCE_ID,
                                                              "jeweller_confirmed_weight"}
    for req in (PriceRequest(sku="SKU-001"), PriceRequest(karat=18, piece_type="ring"),
                PriceRequest(karat=14, piece_type="bracelet", making_override_aed=D("99"))):
        q = price(req, book, rates, now)
        for l in q.lines:
            assert l.source_ids, l
            assert set(l.source_ids) <= valid, l
        assert q.gold_rate_id in {r.id for r in rates}


def test_lines_add_up_to_total(book, rates, now):
    for req in (PriceRequest(sku="SKU-001"), PriceRequest(karat=14, piece_type="bracelet")):
        q = price(req, book, rates, now)
        assert sum(l.low for l in q.lines) == q.total_low
        assert sum(l.high for l in q.lines) == q.total_high


def test_latest_rate_wins_and_future_rate_ignored(rates, now):
    newer = rate(7, 18, "230.00", at=datetime(2026, 11, 15, 11, 0))
    future = rate(8, 18, "999.00", at=datetime(2026, 11, 16, 9, 0))
    assert current_rate(rates + [newer, future], 18, now).id == "gr_000007"


def test_missing_rate_refuses(book, now):
    with pytest.raises(MissingRateError):
        price(PriceRequest(sku="SKU-001"), book, [], now)


def test_stale_rate_refuses(book, rates, now):
    with pytest.raises(StaleRateError):
        price(PriceRequest(sku="SKU-001"), book, rates, now, max_rate_age=timedelta(hours=2))
    price(PriceRequest(sku="SKU-001"), book, rates, now, max_rate_age=timedelta(hours=4))


def test_no_weight_band_refuses_rather_than_guessing(book, rates, now):
    with pytest.raises(MissingPriceBookRowError):
        price(PriceRequest(karat=21, piece_type="necklace"), book, rates, now)


def test_per_carat_stone_without_carat_asks_for_input(book, rates, now):
    req = PriceRequest(karat=18, piece_type="ring", stones=[StoneRequest(type="diamond", quality="VS1-G")])
    with pytest.raises(MissingInputError):
        price(req, book, rates, now)


def test_unknown_sku_refuses(book, rates, now):
    with pytest.raises(MissingPriceBookRowError):
        price(PriceRequest(sku="NOPE"), book, rates, now)


def test_inactive_and_expired_rows_are_ignored(book, rates, now):
    for r in book:
        if r.id == "pb_mk_ring":
            r.effective_to = date(2026, 11, 1)
    # ring rule expired -> falls back to the default percent rule (12% of metal, floor 100)
    q = price(PriceRequest(karat=18, piece_type="ring"), book, rates, now)
    making = next(l for l in q.lines if l.code is LineCode.MAKING)
    assert making.source_ids == ["pb_mk_default"]
    assert (making.low, making.high) == (D("108.00"), D("162.00"))  # 12% of 900 / 1350


def test_vat_rate_is_a_parameter(book, rates, now):
    q = price(PriceRequest(sku="SKU-002"), book, rates, now, vat_rate=D("0.10"))
    assert q.total_low == D("6600.00")


def test_money_rounds_half_up():
    assert money(D("291.9375")) == D("291.94")
    assert money(D("0.005")) == D("0.01")
