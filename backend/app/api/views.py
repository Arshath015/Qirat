"""Read models shared by the customer chat, the approval screen and the trace view."""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from app.db.models import AuditLog, Case, Inbox, JobTicket, Outbox, QuoteRow
from app.pricing.types import Quote
from app.spec.schema import Spec
from app.tools.core import ToolContext
from app.tools.impl import MatchIn, match_inventory


def media_url(ctx: ToolContext, path: str | None) -> str | None:
    if not path:
        return None
    try:
        rel = Path(path).resolve().relative_to(ctx.media_dir.resolve())
    except ValueError:
        return None
    return "/api/media/" + rel.as_posix()


def conversation(ctx: ToolContext, case_id: str) -> list[dict]:
    msgs = [{"direction": "in", "kind": "message", "body": m.body, "ts": m.ts.isoformat(),
             "has_image": bool(m.image_path), "pdf_url": None} for m in
            ctx.session.query(Inbox).filter_by(case_id=case_id)]
    msgs += [{"direction": "out", "kind": m.kind, "body": m.body, "ts": m.sent_at.isoformat(), "has_image": False,
              "pdf_url": media_url(ctx, m.pdf_path)} for m in ctx.session.query(Outbox).filter_by(case_id=case_id)]
    return sorted(msgs, key=lambda m: m["ts"])


def case_view(ctx: ToolContext, case: Case) -> dict:
    st = case.state_json or {}
    return {"case_id": case.id, "status": case.status, "language": case.language, "waiting": st.get("waiting"),
            "pending_fields": st.get("pending_fields", []), "finished": st.get("finished", False),
            "outcome": st.get("outcome"), "quote_status": st.get("quote_status"), "messages": conversation(ctx, case.id)}


def spec_rows(spec: Spec, flag_below: float) -> list[dict]:
    """Flat rows for the approval screen: value, confidence, source, and whether it needs a closer look."""
    def show(name, a):
        v = a.value
        if v is None:
            return None
        if name == "stones":
            return ", ".join(f"{s.count}x {s.type}" + (f" {s.carat_each}ct" if s.carat_each else "") +
                             f" ({s.role})" for s in v)
        if name == "size":
            return f"{v.number} ({v.kind})"
        return str(v)
    rows = []
    for name in ("piece_type", "metal", "karat", "colour", "stones", "size", "engraving", "budget_aed", "style_notes"):
        a = getattr(spec, name)
        rows.append({"field": name, "value": show(name, a), "confidence": a.confidence,
                     "source": a.source.value if a.source else None,
                     "flagged": (a.value is None and name in ("piece_type", "karat", "colour", "size"))
                     or (a.value is not None and a.confidence < flag_below)})
    return rows


def quote_detail(ctx: ToolContext, row: QuoteRow) -> dict:
    spec = Spec.model_validate(row.spec_json) if row.spec_json else Spec()
    quote = Quote.model_validate(row.quote_json)
    matches = match_inventory(ctx, MatchIn(spec=spec))
    case = ctx.session.get(Case, row.case_id)
    st = (case.state_json if case else None) or {}
    prev = row.preview_json or {}
    versions = [{"id": q.id, "version": q.version, "status": q.status, "kind": q.kind,
                 "total_low": q.quote_json["total_low"], "total_high": q.quote_json["total_high"]}
                for q in ctx.session.query(QuoteRow).filter_by(case_id=row.case_id).order_by(QuoteRow.version)]
    ticket = ctx.session.query(JobTicket).filter_by(quote_id=row.id).first()
    flags = list(row.flags_json or [])
    return {
        "quote_id": row.id, "case_id": row.case_id, "version": row.version, "status": row.status,
        "supersedes": row.supersedes, "kind": row.kind, "language": case.language if case else "en",
        "flags": flags,
        "needs_close_look": any(f.startswith(("low_confidence", "missing", "side_stones", "preview", "over_budget", "may_exceed")) for f in flags),
        "spec": spec.model_dump(mode="json"),
        "spec_rows": spec_rows(spec, ctx.settings.flag_below_confidence),
        "quote": quote.model_dump(mode="json"),
        "matches": [m.model_dump(mode="json") for m in matches.candidates],
        "chosen_sku": st.get("chosen_sku") or (st.get("top_sku") if st.get("top_reliable") else None),
        "confirmed_weight_g": st.get("confirmed_weight_g"), "making_override_aed": st.get("making_override_aed"),
        "preview": {"status": prev.get("status"), "label": prev.get("label"),
                    "image_url": media_url(ctx, prev.get("image_path")),
                    "glb_url": "/api/assets/demo_ring.glb" if prev.get("glb_path") else None,
                    "glb_note": prev.get("glb_note"), "error": prev.get("error"), "provider": prev.get("provider")},
        "versions": versions, "approved_by": row.approved_by, "rejected_reason": row.rejected_reason,
        "job_ticket_id": ticket.id if ticket else None, "conversation": conversation(ctx, row.case_id),
    }


def trace(ctx: ToolContext, case_id: str) -> list[dict]:
    rows = ctx.session.query(AuditLog).filter_by(case_id=case_id).order_by(AuditLog.step_no).all()
    return [{"step": r.step_no, "ts": r.ts.isoformat(), "tool": r.tool, "decided_by": r.decided_by,
             "reason": r.reason, "input": r.input_json, "output": r.output_json, "confidence": r.confidence,
             "latency_ms": r.latency_ms, "error": r.error} for r in rows]
