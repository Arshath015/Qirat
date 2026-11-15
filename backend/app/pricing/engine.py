"""Pure pricing engine. No LLM, no I/O, no clock reads (``now`` is a parameter).

    price = weight_g x gold_rate[karat] + making_charge + stones + VAT

* Stock piece (``sku``) -> exact price: weight comes from the stock row.
* Custom piece -> low-high range: weight comes from a ``weight_band`` row, unless
  the jeweller has confirmed a weight, which makes it exact.
* Every line lists the ids of the rows it came from.
* Money is Decimal, rounded half-up to 0.01 AED per line; VAT is charged on the sum of
  the rounded lines so the printed lines always add up to the printed total.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Sequence

from .types import (
    GoldRateRow,
    LineCode,
    MakingType,
    MissingInputError,
    MissingPriceBookRowError,
    MissingRateError,
    PriceBookRow,
    PriceLine,
    PriceRequest,
    Quote,
    QuoteKind,
    RowType,
    StaleRateError,
    StoneUnit,
)

CENT = Decimal("0.01")
VAT_SOURCE_ID = "config:vat_rate"
OVERRIDE_SOURCE_ID = "jeweller_override"


def money(x: Decimal) -> Decimal:
    return x.quantize(CENT, rounding=ROUND_HALF_UP)


def current_rate(rates: Sequence[GoldRateRow], karat: int, now: datetime,
                 max_age: timedelta | None = None) -> GoldRateRow:
    """Latest rate for ``karat`` effective at or before ``now`` (the log is append-only)."""
    eligible = [r for r in rates if r.karat == karat and r.effective_at <= now]
    if not eligible:
        raise MissingRateError(f"No gold rate logged for {karat}K at {now.isoformat()}.")
    row = max(eligible, key=lambda r: (r.effective_at, r.id))
    if max_age is not None and now - row.effective_at > max_age:
        raise StaleRateError(
            f"Latest {karat}K rate ({row.id}) is from {row.effective_at.isoformat()}, older than {max_age}."
        )
    return row


class _Book:
    """Read-only view of the price_book rows that are current on a date."""

    def __init__(self, rows: Sequence[PriceBookRow], on: date):
        self.rows = [r for r in rows if r.is_current(on)]
        self.by_id = {r.id: r for r in self.rows}

    def stock(self, sku: str) -> PriceBookRow:
        for r in self.rows:
            if r.row_type is RowType.STOCK_PIECE and r.sku == sku:
                return r
        raise MissingPriceBookRowError(f"No active stock piece with sku {sku!r}.")

    def weight_band(self, piece_type: str, size_class: str, karat: int) -> PriceBookRow:
        cands = [r for r in self.rows if r.row_type is RowType.WEIGHT_BAND
                 and r.piece_type == piece_type and r.size_class == size_class
                 and r.karat in (None, karat)]
        if not cands:
            raise MissingPriceBookRowError(
                f"No weight band for {piece_type!r} / {size_class!r}; the jeweller must enter a weight."
            )
        # Prefer a band specific to this karat, then lowest id for determinism.
        return sorted(cands, key=lambda r: (r.karat is None, r.id))[0]

    def making_rule(self, piece_type: str | None, karat: int) -> PriceBookRow:
        cands = [r for r in self.rows if r.row_type is RowType.MAKING_RULE
                 and r.piece_type in (None, piece_type) and r.karat in (None, karat)]
        if not cands:
            raise MissingPriceBookRowError(f"No making rule for {piece_type!r} {karat}K.")
        return sorted(cands, key=lambda r: ((r.piece_type is None) + (r.karat is None), r.id))[0]

    def stone_rate(self, stone_type: str, quality: str | None) -> PriceBookRow:
        cands = [r for r in self.rows if r.row_type is RowType.STONE_RATE and r.stone_type == stone_type]
        exact = [r for r in cands if quality is not None and r.stone_quality == quality]
        generic = [r for r in cands if r.stone_quality is None]
        pool = exact or generic
        if not pool:
            raise MissingPriceBookRowError(f"No stone rate for {stone_type!r} quality {quality!r}.")
        return sorted(pool, key=lambda r: r.id)[0]


def _n(d: Decimal) -> str:
    """A Decimal without trailing zeros, for human-readable formulas: 15.0000 -> 15, 30.50 -> 30.5."""
    return format(d.normalize(), "f")


def _making_amount(rule: PriceBookRow, weight: Decimal, metal_value: Decimal) -> tuple[Decimal, str]:
    if rule.making_type is MakingType.PER_GRAM:
        raw, formula = weight * rule.making_value, f"{_n(weight)}g x {_n(rule.making_value)} AED/g"
    elif rule.making_type is MakingType.PERCENT:
        raw, formula = metal_value * rule.making_value / 100, f"{_n(rule.making_value)}% of metal {metal_value}"
    elif rule.making_type is MakingType.FLAT:
        raw, formula = rule.making_value, f"flat {_n(rule.making_value)} AED"
    else:  # pragma: no cover - guarded by schema
        raise MissingPriceBookRowError(f"Making rule {rule.id} has no making_type.")
    amount = money(raw)
    if rule.making_min_aed is not None and amount < rule.making_min_aed:
        amount, formula = money(rule.making_min_aed), f"{formula}, floor {_n(rule.making_min_aed)} AED"
    return amount, formula


def _stone_line(rate: PriceBookRow, count: int, carat_each: Decimal | None, label: str,
                extra_ids: list[str]) -> PriceLine:
    if rate.stone_unit is StoneUnit.PER_CARAT:
        if carat_each is None:
            raise MissingInputError(f"Carat weight needed to price {label}.")
        raw = rate.stone_price_aed * carat_each * count
        formula = f"{count} x {carat_each}ct x {rate.stone_price_aed} AED/ct"
    else:
        raw = rate.stone_price_aed * count
        formula = f"{count} x {rate.stone_price_aed} AED/piece"
    amt = money(raw)
    return PriceLine(code=LineCode.STONE, label=label, low=amt, high=amt, formula=formula,
                     source_ids=[rate.id, *extra_ids])


def price(request: PriceRequest, price_book: Sequence[PriceBookRow], gold_rates: Sequence[GoldRateRow],
          now: datetime, *, vat_rate: Decimal = Decimal("0.05"), currency: str = "AED",
          max_rate_age: timedelta | None = None) -> Quote:
    book = _Book(price_book, now.date())
    assumptions: list[str] = []
    stones: list[tuple[PriceBookRow, int, Decimal | None, str, list[str]]] = []
    stock: PriceBookRow | None = None
    weight_ids: list[str]

    if request.sku is not None:
        stock = book.stock(request.sku)
        if stock.weight_g is None or stock.karat is None:
            raise MissingPriceBookRowError(f"Stock piece {stock.id} lacks weight or karat.")
        karat, w_lo, w_hi, weight_ids = stock.karat, stock.weight_g, stock.weight_g, [stock.id]
        piece_type = stock.piece_type
        for ref in stock.stones:
            rate_row = book.by_id.get(ref.stone_rate_id)
            if rate_row is None:
                raise MissingPriceBookRowError(f"Stone rate {ref.stone_rate_id} for {stock.id} is not active.")
            stones.append((rate_row, ref.count, ref.carat_each, f"{rate_row.stone_type} (set in {stock.sku})", [stock.id]))
        kind = QuoteKind.EXACT
    else:
        if request.karat is None or request.piece_type is None:
            raise MissingInputError("Custom pricing needs karat and piece_type.")
        karat, piece_type = request.karat, request.piece_type
        if request.confirmed_weight_g is not None:
            w_lo = w_hi = request.confirmed_weight_g
            weight_ids = ["jeweller_confirmed_weight"]
            kind = QuoteKind.EXACT
            assumptions.append("Weight confirmed by the jeweller.")
        else:
            band = book.weight_band(piece_type, request.size_class, karat)
            if band.weight_min_g is None or band.weight_max_g is None:
                raise MissingPriceBookRowError(f"Weight band {band.id} lacks min/max weight.")
            w_lo, w_hi, weight_ids = band.weight_min_g, band.weight_max_g, [band.id]
            kind = QuoteKind.RANGE
            assumptions.append("Estimated weight range; the jeweller confirms the final weight.")
        for s in request.stones:
            stones.append((book.stone_rate(s.type, s.quality), s.count, s.carat_each,
                           f"{s.type} x{s.count}", []))

    rate = current_rate(gold_rates, karat, now, max_rate_age)
    lines: list[PriceLine] = []

    metal_lo, metal_hi = money(w_lo * rate.rate_aed_per_g), money(w_hi * rate.rate_aed_per_g)
    lines.append(PriceLine(
        code=LineCode.METAL, label=f"{karat}K gold", low=metal_lo, high=metal_hi,
        formula=(f"{w_lo}g x {rate.rate_aed_per_g} AED/g" if w_lo == w_hi
                 else f"{w_lo}-{w_hi}g x {rate.rate_aed_per_g} AED/g"),
        source_ids=[rate.id, *weight_ids]))

    # Making charge
    if request.making_override_aed is not None:
        amt = money(request.making_override_aed)
        lines.append(PriceLine(code=LineCode.MAKING, label="Making charge (jeweller set)", low=amt, high=amt,
                               formula=f"flat {amt} AED", source_ids=[OVERRIDE_SOURCE_ID]))
    else:
        if stock is not None and stock.making_override_aed is not None:
            amt = money(stock.making_override_aed)
            lines.append(PriceLine(code=LineCode.MAKING, label="Making charge (per-SKU)", low=amt, high=amt,
                                   formula=f"flat {amt} AED", source_ids=[stock.id]))
        else:
            rule = (book.by_id[stock.making_rule_id] if stock is not None and stock.making_rule_id
                    else book.making_rule(piece_type, karat))
            lo, f_lo = _making_amount(rule, w_lo, metal_lo)
            hi, f_hi = _making_amount(rule, w_hi, metal_hi)
            lines.append(PriceLine(code=LineCode.MAKING, label="Making charge", low=lo, high=hi,
                                   formula=f_lo if lo == hi else f"{f_lo} .. {f_hi}", source_ids=[rule.id]))

    for rate_row, count, carat_each, label, extra in stones:
        lines.append(_stone_line(rate_row, count, carat_each, label, extra))

    sub_lo, sub_hi = sum((l.low for l in lines), Decimal(0)), sum((l.high for l in lines), Decimal(0))
    vat_lo, vat_hi = money(sub_lo * vat_rate), money(sub_hi * vat_rate)
    lines.append(PriceLine(code=LineCode.VAT, label=f"VAT {vat_rate * 100:.0f}%", low=vat_lo, high=vat_hi,
                           formula=f"{vat_rate * 100:.0f}% of subtotal", source_ids=[VAT_SOURCE_ID]))

    return Quote(
        kind=kind, currency=currency, sku=request.sku, karat=karat, weight_low_g=w_lo, weight_high_g=w_hi,
        gold_rate_id=rate.id, gold_rate_aed_per_g=rate.rate_aed_per_g, gold_rate_as_of=rate.effective_at,
        vat_rate=vat_rate, lines=lines, subtotal_low=sub_lo, subtotal_high=sub_hi,
        total_low=sub_lo + vat_lo, total_high=sub_hi + vat_hi, assumptions=assumptions)

