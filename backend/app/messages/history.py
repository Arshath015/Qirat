"""Small, redacted conversation context for turn understanding."""
from __future__ import annotations

import re

from sqlalchemy.orm import Session

from app.db.models import Inbox, Outbox
from app.privacy.redaction import redact_phones


_EMAIL = re.compile(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b")


def recent_conversation(session: Session, case_id: str, limit: int | None = None) -> list[dict[str, str]]:
    incoming_query = session.query(Inbox).filter_by(case_id=case_id).order_by(Inbox.id.desc())
    outgoing_query = session.query(Outbox).filter_by(case_id=case_id).order_by(Outbox.id.desc())
    if limit is not None:
        incoming_query = incoming_query.limit(limit)
        outgoing_query = outgoing_query.limit(limit)
    incoming = incoming_query.all()
    outgoing = outgoing_query.all()
    messages = [
        (message.ts, 0, message.id, "customer", "message", message.body) for message in incoming
    ] + [
        (message.sent_at, 1, message.id, "assistant", message.kind, message.body) for message in outgoing
    ]
    messages.sort(key=lambda message: (message[0], message[1], message[2]))
    return [
        {"speaker": speaker, "kind": kind, "text": _EMAIL.sub("[removed]", redact_phones(text or ""))}
        for _, _, _, speaker, kind, text in (messages[-limit:] if limit is not None else messages)
    ]
