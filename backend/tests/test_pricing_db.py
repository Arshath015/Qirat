from datetime import datetime
from decimal import Decimal as D

from app.db import models  # noqa: F401  (registers tables)
from app.db.base import Base, make_engine, make_session_factory
from app.pricing.engine import price
from app.pricing.repo import append_gold_rate, load_gold_rates, load_price_book, save_price_book_row
from app.pricing.types import PriceRequest


def test_db_round_trip_matches_in_memory(book, rates, now):
    engine = make_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = make_session_factory(engine)
    with Session.begin() as s:
        for r in book:
            save_price_book_row(s, r)
        for r in rates:
            append_gold_rate(s, r.karat, r.rate_aed_per_g, effective_at=r.effective_at)
    with Session() as s:
        db_book, db_rates = load_price_book(s), load_gold_rates(s)
    for req in (PriceRequest(sku="SKU-001"), PriceRequest(karat=18, piece_type="ring")):
        a = price(req, book, rates, now)
        b = price(req, db_book, db_rates, now)
        assert (a.total_low, a.total_high) == (b.total_low, b.total_high)


def test_gold_rate_log_is_append_only_with_sequential_ids():
    engine = make_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    Session = make_session_factory(engine)
    with Session.begin() as s:
        a = append_gold_rate(s, 24, D("300.00"), effective_at=datetime(2026, 11, 15, 8))
        b = append_gold_rate(s, 24, D("305.00"), effective_at=datetime(2026, 11, 15, 10), note="correction")
    assert (a.id, b.id) == ("gr_000001", "gr_000002")
    with Session() as s:
        assert len(load_gold_rates(s)) == 2
