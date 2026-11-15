from decimal import Decimal as D

import pytest

from app.db import models  # noqa: F401
from app.db.base import Base, make_engine, make_session_factory
from app.db.models import NumberCheckLog
from app.numcheck.check import (
    NumberCheckBlocked, allowed_from_quote, check_quote_text, check_text, extract_numbers, guard,
)
from app.numcheck.format import format_amount
from app.pricing.engine import price
from app.pricing.types import PriceRequest


@pytest.fixture
def quote(book, rates, now):
    return price(PriceRequest(sku="SKU-001"), book, rates, now)  # total 6130.69


@pytest.fixture
def session():
    engine = make_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with make_session_factory(engine).begin() as s:
        yield s


def test_extract_handles_separators_and_scripts():
    assert extract_numbers("AED 6,130.69 and 291.94") == [D("6130.69"), D("291.94")]
    assert extract_numbers("٦٬١٣٠٫٦٩ درهم") == [D("6130.69")]
    assert extract_numbers("18K, 5.250g, 5%") == [D("18"), D("5.250"), D("5")]


def test_extract_ignores_identifiers_dates_times():
    text = "Quote Q-2026-0042 for SKU-001 (gr_000004) valid until 2026-11-20 at 17:30, total 100"
    assert extract_numbers(text) == [D("100")]


def test_clean_message_passes(quote):
    text = f"Your ring (SKU-001, 18K) is AED {format_amount(quote.total_low)} incl. 5% VAT."
    assert check_quote_text(text, quote).ok


def test_arabic_rendering_round_trips(quote):
    text = f"السعر {format_amount(quote.total_low, 'ar')} درهم شامل ضريبة ٥٪ لعيار ١٨"
    r = check_quote_text(text, quote)
    assert r.ok, r


def test_changed_total_is_blocked(quote):
    r = check_quote_text("Your total is AED 6,130.96 incl. VAT.", quote)
    assert not r.ok and "6130.96" in r.mismatches
    assert r.missing == ["6130.69"]  # the real total is absent too


def test_invented_number_is_blocked(quote):
    r = check_quote_text(f"AED {quote.total_low} -- a 10% discount applies", quote)
    assert not r.ok and r.mismatches == ["10"]


def test_customer_supplied_number_allowed_only_when_declared(quote):
    text = f"Total {quote.total_low}, within your AED 6,000 budget? No, above it."
    assert not check_quote_text(text, quote).ok
    assert check_quote_text(text, quote, customer_numbers=[D("6000")]).ok


def test_range_quote_requires_both_ends(book, rates, now):
    q = price(PriceRequest(karat=18, piece_type="ring"), book, rates, now)  # 1102.50 - 1606.50
    ok = check_quote_text("Estimate AED 1,102.50 to 1,606.50.", q)
    assert ok.ok
    assert check_quote_text("Estimate AED 1,102.50.", q).missing == ["1606.50"]


def test_numbers_inside_line_formulas_are_allowed(quote):
    # counts, carats and per-gram rates come from the engine's own formula strings
    assert D("0.5") in allowed_from_quote(quote) and D("30") in allowed_from_quote(quote)


def test_check_text_with_explicit_allowed_set():
    assert check_text("Total 10 and 20", [D("10"), D("20")]).ok
    assert check_text("Total 10 and 21", [D("10"), D("20")]).mismatches == ["21"]


def test_guard_logs_every_check_and_raises_on_mismatch(session, quote):
    guard(session, f"Total {format_amount(quote.total_low)}", quote, ref="Q-1", require_totals=True)
    with pytest.raises(NumberCheckBlocked) as e:
        guard(session, "Total 7,000.00", quote, target="pdf", ref="Q-1")
    assert e.value.result.mismatches == ["7000.00"]
    rows = session.query(NumberCheckLog).order_by(NumberCheckLog.id).all()
    assert [(r.target, r.ok) for r in rows] == [("message", True), ("pdf", False)]
    assert rows[1].mismatches_json == ["7000.00"] and rows[1].target_ref == "Q-1"


def test_format_amount():
    assert format_amount(D("6130.69")) == "6,130.69"
    assert format_amount(D("6130.69"), "ar") == "٦٬١٣٠٫٦٩"
