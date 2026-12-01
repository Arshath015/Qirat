"""Approval state machine. Nothing is sent to a customer unless a quote is `approved` here.

draft -> pending_approval -> approved -> sent
                          -> rejected
(editing a quote creates a new version and supersedes the old one: see step 5)
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Session

from app.db.models import Case, QuoteBundle, QuoteRow


class ApprovalError(Exception):
    pass


def _get(session: Session, quote_id: str) -> QuoteRow:
    row = session.get(QuoteRow, quote_id)
    if row is None:
        raise ApprovalError(f"Unknown quote {quote_id}.")
    return row


# Flags on a field that drives the price (karat, size, stones, piece type) while the customer never settled it. A chip among
# others is easy to miss, so the jeweller must acknowledge each of these by name before the quote can be approved (F2-4).
ACK_FLAGS = ("unconfirmed:karat", "low_confidence:karat", "unconfirmed:size", "unconfirmed:stones", "unconfirmed:piece_type")


def ack_required(flags: list[str] | None) -> list[str]:
    return [f for f in ACK_FLAGS if f in (flags or [])]


def in_bundle(session: Session, quote_id: str) -> bool:
    return session.query(QuoteBundle).filter(
        (QuoteBundle.custom_quote_id == quote_id) | (QuoteBundle.stock_quote_id == quote_id)).first() is not None


def _not_alone(session: Session, quote_id: str, via_bundle: bool) -> None:
    if not via_bundle and in_bundle(session, quote_id):
        raise ApprovalError(f"Quote {quote_id} belongs to a custom-and-stock bundle: decide it together with the other option, "
                            "from the bundle.")


def approve(session: Session, quote_id: str, user: str, now: datetime, acknowledged: list[str] | None = None,
            *, via_bundle: bool = False) -> QuoteRow:
    _not_alone(session, quote_id, via_bundle)
    row = _get(session, quote_id)
    if row.status != "pending_approval":
        raise ApprovalError(f"Quote {quote_id} is {row.status}, not pending approval.")
    case = session.get(Case, row.case_id)
    state = (case.state_json if case else None) or {}
    if state.get("approval_followup_pending") and state.get("approval_followup_quote_id") == quote_id:
        raise ApprovalError("Approval is paused until the customer replies to the follow-up.")
    missing = [f for f in ack_required(row.flags_json) if f not in (acknowledged or [])]
    if missing:
        raise ApprovalError("Acknowledge these before approving: " + ", ".join(missing) + ". Each is a price-driving detail the "
                            "customer never confirmed. Check it with them, correct it in the editor, or acknowledge it.")
    if ack_required(row.flags_json):
        row.flags_json = [*(row.flags_json or []), *[f"acknowledged:{f}" for f in ack_required(row.flags_json)]]
    row.status, row.approved_by, row.approved_at = "approved", user, now
    session.flush()
    return row


def reject(session: Session, quote_id: str, user: str, reason: str, now: datetime, *, via_bundle: bool = False) -> QuoteRow:
    _not_alone(session, quote_id, via_bundle)
    row = _get(session, quote_id)
    if row.status != "pending_approval":
        raise ApprovalError(f"Quote {quote_id} is {row.status}, not pending approval.")
    row.status, row.approved_by, row.approved_at, row.rejected_reason = "rejected", user, now, reason
    session.flush()
    return row
