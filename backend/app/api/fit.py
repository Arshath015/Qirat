"""Does this quote match what the customer asked for? Shown to the jeweller before approving, and especially for a version the
jeweller re-priced or swapped for a stock piece, so a quote that is drifting away from the customer's call is seen at once
(for example: the customer said under AED 8,000 and the quote is AED 10,000).

The customer's call is the FIRST quote of the case (its spec is what the assistant gathered from the customer); the quote being
looked at is compared against it field by field, plus the budget against the quote's total.
"""
from __future__ import annotations

from decimal import Decimal

from app.db.models import QuoteRow
from app.pricing.repo import load_price_book
from app.pricing.types import RowType
from app.spec.schema import Spec


def _first_spec(ctx, row: QuoteRow) -> Spec | None:
    first = (ctx.session.query(QuoteRow).filter(QuoteRow.case_id == row.case_id).order_by(QuoteRow.created_at, QuoteRow.id).first())
    src = first if first is not None and first.spec_json else row
    return Spec.model_validate(src.spec_json) if src.spec_json else None


def _centre(spec: Spec | None):
    return spec.centre_stone() if spec is not None else None


def _stone_words(type_: str | None, carat) -> str | None:
    if not type_:
        return None
    return f"{type_}" + (f", {Decimal(str(carat)).normalize():f} ct" if carat is not None else "")


def quote_fit(ctx, row: QuoteRow) -> dict:
    """{"overall": close|differs|away, "budget": {...}|None, "checks": [{field, label, wanted, got, status}]}"""
    wanted = _first_spec(ctx, row)
    got_spec = Spec.model_validate(row.spec_json) if row.spec_json else wanted
    q = row.quote_json
    sku = q.get("sku")
    book = load_price_book(ctx.session) if sku else []
    stock = next((r for r in book if r.row_type is RowType.STOCK_PIECE and r.sku == sku), None)
    rates = {r.id: r for r in book if r.row_type is RowType.STONE_RATE}
    checks: list[dict] = []

    def add(field: str, label: str, w, g) -> None:
        if w in (None, ""):
            return  # the customer never said: nothing to compare
        status = "unknown" if g in (None, "") else "match" if str(w).lower() == str(g).lower() else "differs"
        checks.append({"field": field, "label": label, "wanted": str(w), "got": None if g in (None, "") else str(g), "status": status})

    # piece, karat, colour
    add("piece_type", "Piece", wanted.piece_type.value if wanted and wanted.piece_type.present else None,
        stock.piece_type if stock else (got_spec.piece_type.value if got_spec and got_spec.piece_type.present else None))
    add("karat", "Karat", f"{wanted.karat.value}K" if wanted and wanted.karat.present else None, f"{q.get('karat')}K" if q.get("karat") else None)
    add("colour", "Gold colour", wanted.colour.value if wanted and wanted.colour.present else None,
        stock.colour if stock else (got_spec.colour.value if got_spec and got_spec.colour.present else None))

    # the centre stone
    wc = _centre(wanted)
    if wc is not None and wc.type not in ("", "unknown"):
        if stock is not None:
            main = max(stock.stones, key=lambda s: (s.carat_each or Decimal(0)) * s.count, default=None)
            rate = rates.get(main.stone_rate_id) if main else None
            gtext = _stone_words(rate.stone_type if rate else None, main.carat_each if main else None) if main else "no stones"
        else:
            gc = _centre(got_spec)
            gtext = _stone_words(gc.type, gc.carat_each) if gc is not None else None
        add("centre_stone", "Centre stone", _stone_words(wc.type, wc.carat_each), gtext)

    # size
    if wanted and wanted.size.present and wanted.piece_type.value in ("ring", "bangle"):
        add("size", "Size", f"{wanted.size.value.number:f}".rstrip("0").rstrip("."),
            (f"{got_spec.size.value.number:f}".rstrip("0").rstrip(".") if got_spec and got_spec.size.present else None)
            if stock is None else "stock piece (as made)")
    elif wanted and wanted.size_deferred and wanted.piece_type.value in ("ring", "bangle"):
        checks.append({"field": "size", "label": "Size", "wanted": "decide later", "got": "to be confirmed with the customer", "status": "unknown"})

    # the budget: the customer's own number against what this quote costs
    budget = None
    if wanted is not None and wanted.budget_aed.present:
        b = Decimal(str(wanted.budget_aed.value))
        low, high = Decimal(q["total_low"]), Decimal(q["total_high"])
        if high <= b:
            status, over = "within", None
        elif low <= b:
            status, over = "may_exceed", high - b
        else:
            status, over = "over", low - b
        budget = {"budget": str(b), "total_low": str(low), "total_high": str(high), "status": status,
                  "over_by": str(over) if over is not None else None,
                  "over_pct": f"{(over / b * 100):.0f}" if over is not None and b else None,
                  "flex": (wanted.budget_flex or (got_spec.budget_flex if got_spec else None))}  # fixed | flexible | None (never asked)
    differs = any(c["status"] == "differs" for c in checks)
    overall = "away" if budget and budget["status"] == "over" else "differs" if differs or (budget and budget["status"] == "may_exceed") else "close"
    return {"overall": overall, "budget": budget, "checks": checks}
