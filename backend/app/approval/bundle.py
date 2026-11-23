"""Bundles: a custom quote and a stock-piece quote for one case, decided together.

The jeweller approves one, both or neither; whatever is approved goes to the customer. Each quote keeps its own row and its own
status (so history, PDFs, the number check and the acknowledgement gate all work per quote); the bundle only ties the two
together. A quote inside a bundle cannot be approved, rejected or edited on its own, only through its bundle, so the two can
never drift into a half-decided state.
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.approval import service
from app.db.models import QuoteBundle, QuoteRow

OPTIONS = ("custom", "stock")
KARATS_KIND = "karats"  # stored in stock_sku: a bundle of the SAME custom piece in two karats (no stock piece), "custom" = the first


def _next_id(session: Session, now: datetime) -> str:  # same scheme as tools.core.next_id (not imported: that package imports this one)
    return f"B-{now.year}-{session.scalar(select(func.count()).select_from(QuoteBundle)) + 1:04d}"


def bundle_of(session: Session, quote_id: str) -> QuoteBundle | None:
    return (session.query(QuoteBundle)
            .filter(or_(QuoteBundle.custom_quote_id == quote_id, QuoteBundle.stock_quote_id == quote_id)).first())


def is_karats(bundle: QuoteBundle) -> bool:
    return bundle.stock_sku == KARATS_KIND


def option_of(bundle: QuoteBundle, quote_id: str) -> str:
    return "custom" if bundle.custom_quote_id == quote_id else "stock"


def quote_ids(bundle: QuoteBundle) -> dict[str, str]:
    return {"custom": bundle.custom_quote_id, "stock": bundle.stock_quote_id}


def create_bundle(session: Session, now: datetime, *, case_id: str, custom_quote_id: str, stock_quote_id: str,
                  stock_sku: str) -> QuoteBundle:
    b = QuoteBundle(id=_next_id(session, now), case_id=case_id, custom_quote_id=custom_quote_id,
                    stock_quote_id=stock_quote_id, stock_sku=stock_sku, status="pending", created_at=now)
    session.add(b)
    session.flush()
    return b


def ack_needed(session: Session, bundle: QuoteBundle, options: list[str]) -> list[str]:
    """Flags that must be acknowledged by name for the options that are being approved."""
    ids = quote_ids(bundle)
    out: list[str] = []
    for o in options:
        for f in service.ack_required(session.get(QuoteRow, ids[o]).flags_json):
            if f not in out:
                out.append(f)
    return out


def decide_bundle(session: Session, bundle_id: str, user: str, now: datetime, *, approve: list[str],
                  acknowledged: list[str] | None = None, reject_reason: str | None = None) -> QuoteBundle:
    """Approve the listed options and reject the rest, in one step (all or nothing)."""
    b = session.get(QuoteBundle, bundle_id)
    if b is None:
        raise service.ApprovalError(f"Unknown bundle {bundle_id}.")
    if b.status != "pending":
        raise service.ApprovalError(f"Bundle {bundle_id} has already been decided.")
    approve = list(dict.fromkeys(approve))
    unknown = [o for o in approve if o not in OPTIONS]
    if unknown:
        raise service.ApprovalError(f"Unknown option(s) {', '.join(unknown)}; choose from {', '.join(OPTIONS)}.")
    ids = quote_ids(b)
    for o in OPTIONS:
        row = session.get(QuoteRow, ids[o])
        if row is None or row.status != "pending_approval":
            raise service.ApprovalError(f"The {o} quote {ids[o]} is {row.status if row else 'missing'}, not pending approval.")
    missing = [f for f in ack_needed(session, b, approve) if f not in (acknowledged or [])]
    if missing:  # checked for every approved option before anything changes
        raise service.ApprovalError("Acknowledge these before approving: " + ", ".join(missing) + ". Each is a price-driving "
                                    "detail the customer never confirmed. Check it with them, correct it, or acknowledge it.")
    for o in OPTIONS:
        if o in approve:
            service.approve(session, ids[o], user, now, acknowledged, via_bundle=True)
        else:
            service.reject(session, ids[o], user, reject_reason or "Not offered to the customer.", now, via_bundle=True)
    b.status, b.decided_by, b.decided_at = "decided", user, now
    session.flush()
    return b
