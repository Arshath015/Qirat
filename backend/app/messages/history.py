"""Small, redacted conversation context for turn understanding."""
from __future__ import annotations

import re

from sqlalchemy.orm import Session

from app.db.models import Inbox, Outbox
from app.privacy.redaction import redact_phones


_EMAIL = re.compile(r"\b[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}\b")
# The most conversation, in characters, sent with one model request. A long chat sent whole can exceed the model's per-minute
# request size, and then every turn after that point would silently fall back to the rules.
MAX_CHARS = 5000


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
    cleaned = [
        {"speaker": speaker, "kind": kind, "text": _EMAIL.sub("[removed]", redact_phones(text or ""))}
        for _, _, _, speaker, kind, text in (messages[-limit:] if limit is not None else messages)
    ]
    return _within(cleaned, MAX_CHARS)


def _within(messages: list[dict[str, str]], budget: int) -> list[dict[str, str]]:
    """The opening request and as many of the latest messages as fit."""
    if sum(len(m["text"]) for m in messages) <= budget:
        return messages
    first = {**messages[0], "text": messages[0]["text"][:600]}
    kept: list[dict[str, str]] = []
    used = len(first["text"])
    for message in reversed(messages[1:]):
        if kept and used + len(message["text"]) > budget:
            break
        kept.append({**message, "text": message["text"][:1200]})
        used += len(kept[-1]["text"])
    return [first, *reversed(kept)]
