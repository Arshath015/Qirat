"""Retention: customer photos and phone numbers are not kept past QIRAT_RETENTION_DAYS.

What is removed once the period has passed:
* uploaded reference photos (files) and everything derived from them (preview images), plus the file paths
  recorded on the case, spec snapshots, quotes and job tickets (a note is left on the ticket);
* the customer's phone number;
* phone-number-looking text inside the customer's own messages and inside the audit log inputs.
The clock starts when the photo was uploaded / the phone number was given / the message was received.
Quote amounts, specs and the audit trail of decisions are kept: they are the shop's business records.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from pathlib import Path

from app.db.models import AuditLog, Case, Customer, Inbox, JobTicket, QuoteRow
from app.tools.core import ToolContext

REDACTED = "[removed]"
# +971 50 123 4567, 00971..., 050-123-4567, 0501234567, and other 9-15 digit runs with common separators
PHONE = re.compile(r"(?<![\w.])(?:\+|00)?\(?\d{1,3}\)?(?:[\s.\-]?\d){7,13}(?![\w])")


def redact_phones(text: str) -> str:
    """Replace phone-like digit runs. Amounts such as 6,000 or 1,102.50 are short and not matched."""
    return PHONE.sub(lambda m: REDACTED if len(re.sub(r"\D", "", m.group(0))) >= 9 else m.group(0), text)


def _unlink(path: str | None) -> bool:
    if not path:
        return False
    try:
        p = Path(path)
        if p.is_file():
            p.unlink()
            return True
    except OSError:
        pass
    return False


def _drop_paths(obj, paths: set[str]):
    """Remove the given file paths from nested JSON (lists of reference images)."""
    if isinstance(obj, dict):
        return {k: _drop_paths(v, paths) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_drop_paths(v, paths) for v in obj if not (isinstance(v, str) and v in paths)]
    return obj


def purge_expired(ctx: ToolContext) -> dict:
    now: datetime = ctx.now()
    cutoff = now - timedelta(days=ctx.settings.retention_days)
    summary = {"photos": 0, "previews": 0, "phones": 0, "messages_redacted": 0, "audit_redacted": 0}
    session = ctx.session

    for case in session.query(Case).filter(Case.photos_json.isnot(None)).all():
        keep, gone = [], set()
        for ph in case.photos_json or []:
            exp = datetime.fromisoformat(ph["expires_at"])
            if exp <= now:
                gone.add(ph["path"])
                summary["photos"] += _unlink(ph["path"])
            else:
                keep.append(ph)
        if not gone:
            continue
        # a path may be stored with either separator (older rows have Windows backslashes): match both spellings
        gone |= {g.replace(chr(92), "/") for g in gone} | {g.replace("/", chr(92)) for g in gone}
        case.photos_json = keep or None
        for q in session.query(QuoteRow).filter_by(case_id=case.id):
            prev = dict(q.preview_json or {})
            if prev.get("image_path"):  # a preview generated from the photo is derived personal data
                summary["previews"] += _unlink(prev["image_path"])
                prev["image_path"] = None
                q.preview_json = prev
            if q.spec_json:
                q.spec_json = _drop_paths(q.spec_json, gone)
        if case.spec_json:
            case.spec_json = _drop_paths(case.spec_json, gone)
        if case.state_json:
            st = _drop_paths(case.state_json, gone)
            if st.get("image_path") in gone:
                st["image_path"] = None
            case.state_json = st
        for t in session.query(JobTicket).filter_by(case_id=case.id):
            t.spec_json = _drop_paths(t.spec_json, gone)
            t.reference_images_json = [p for p in (t.reference_images_json or []) if p not in gone]
            t.notes = ((t.notes or "") + " Reference photo removed after the retention period.").strip()
        for inbox in session.query(Inbox).filter_by(case_id=case.id):
            if inbox.image_path in gone:
                inbox.image_path = None

    for cu in session.query(Customer).filter(Customer.phone.isnot(None), Customer.phone_expires_at <= now).all():
        cu.phone = None
        summary["phones"] += 1

    for m in session.query(Inbox).filter(Inbox.ts <= cutoff).all():
        red = redact_phones(m.body)
        if red != m.body:
            m.body = red
            summary["messages_redacted"] += 1
    for a in session.query(AuditLog).filter(AuditLog.ts <= cutoff).all():
        for col in ("input_json", "output_json"):
            val = getattr(a, col)
            if val is None:
                continue
            raw = json.dumps(val, ensure_ascii=False)
            red = redact_phones(raw)
            if red != raw:
                setattr(a, col, json.loads(red))
                summary["audit_redacted"] += 1
    session.flush()
    return summary
