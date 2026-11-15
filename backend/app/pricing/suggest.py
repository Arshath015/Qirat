"""Budget fitting: which centre-stone size keeps a custom piece within a customer's budget?

Pure code over the pricing engine, no LLM. The agent uses it when a customer gives a budget and wants a smaller (or
unspecified) centre stone: it proposes the LARGEST standard carat size whose whole estimated range (high end included, VAT
included) stays at or under the budget. Every figure it returns is a real pricing-engine quote.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Sequence

from . import engine
from .types import (
    GoldRateRow, PriceBookRow, PriceRequest, PricingError, Quote, StoneRequest,
)

# Standard carat steps offered to customers. Constants in code, so they are always "numbers code produced".
CARAT_STEPS = tuple(Decimal(x) for x in ("0.10", "0.15", "0.20", "0.25", "0.30", "0.40", "0.50", "0.60", "0.75", "1.00",
                                         "1.25", "1.50", "2.00"))
CARAT_OPTIONS_SHORT = tuple(Decimal(x) for x in ("0.25", "0.50", "0.75", "1.00"))


@dataclass
class Suggestion:
    carat: Decimal
    quote: Quote
    stone_type: str


def suggest_centre_carat(base: PriceRequest, centre_index: int, book: Sequence[PriceBookRow],
                         rates: Sequence[GoldRateRow], now: datetime, budget: Decimal, *, vat_rate: Decimal,
                         max_rate_age: timedelta | None = None) -> Suggestion | None:
    """``base`` is a custom-piece request whose stone at ``centre_index`` has no carat yet.

    Returns the largest standard carat whose quote's HIGH total is within ``budget``, or None if even the smallest
    standard size is over budget (or the piece cannot be priced).
    """
    best: Suggestion | None = None
    for carat in CARAT_STEPS:
        stones = [s.model_copy(update={"carat_each": carat}) if i == centre_index else s
                  for i, s in enumerate(base.stones)]
        try:
            q = engine.price(base.model_copy(update={"stones": stones}), book, rates, now, vat_rate=vat_rate,
                             max_rate_age=max_rate_age)
        except PricingError:
            return None
        if q.total_high <= budget:
            best = Suggestion(carat=carat, quote=q, stone_type=stones[centre_index].type)
        else:
            break  # prices only grow with carat
    return best


def stone_request_for_fit(spec_stones, karat: int, piece_type: str, size_class: str = "medium") -> tuple[PriceRequest, int] | None:
    """Build the base request (centre stone carat left open) and the index of the centre stone."""
    # the same stones that would be priced: not "unknown" ones, and not side stones only the photo shows
    spec_stones = [s for s in spec_stones if s.type not in ("", "unknown") and not (s.role == "side" and not s.claimed)]
    stones = [StoneRequest(type=s.type, quality=s.quality, count=s.count, carat_each=s.carat_each, role=s.role)
              for s in spec_stones]
    idx = next((i for i, s in enumerate(spec_stones) if s.role == "center"), None)
    if idx is None:
        return None
    return PriceRequest(karat=karat, piece_type=piece_type, size_class=size_class, stones=stones), idx
