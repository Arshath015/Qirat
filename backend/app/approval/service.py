"""Approval state machine. Nothing is sent to a customer unless a quote is `approved` here.

draft -> pending_approval -> approved -> sent
                          -> rejected
(editing a quote creates a new version and supersedes the old one: see step 5)
"""
from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Session

from app.db.models import QuoteRow


class ApprovalError(Exception):
    pass


def _get(session: Session, quote_id: str) -> QuoteRow:
    row = session.get(QuoteRow, quote_id)
    if row is None:
        raise ApprovalError(f"Unknown quote {quote_id}.")
    return row


def approve(session: Session, quote_id: str, user: str, now: datetime) -> QuoteRow:
    row = _get(session, quote_id)
    if row.status != "pending_approval":
        raise ApprovalError(f"Quote {quote_id} is {row.status}, not pending approval.")
    row.status, row.approved_by, row.approved_at = "approved", user, now
    session.flush()
    return row


def reject(session: Session, quote_id: str, user: str, reason: str, now: datetime) -> QuoteRow:
    row = _get(session, quote_id)
    if row.status != "pending_approval":
        raise ApprovalError(f"Quote {quote_id} is {row.status}, not pending approval.")
    row.status, row.approved_by, row.approved_at, row.rejected_reason = "rejected", user, now, reason
    session.flush()
    return row
