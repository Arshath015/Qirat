"""Jeweller endpoints: queue, quote detail, edit, follow-up, approve, reject, gold rate and trace.

Quotes reach customers only after approval. A jeweller may separately instruct the chat agent to send a
non-quote follow-up, which pauses approval until the customer replies.
"""
from __future__ import annotations

from decimal import Decimal
from pathlib import Path

from fastapi import APIRouter, Body, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from app.approval.followup import FollowupError, FollowupNumberCheckError, draft_customer_message
from app.approval.service import ApprovalError, approve, in_bundle, reject
from app.spec.extract import cross_check_photo
from app.spec.photo import analyze_photo
from app.spec.schema import Spec
from app.approval.edit import QuoteEdits, edit_quote
from app.approval.bundle import bundle_of, decide_bundle, option_of
from app.db.models import Case, Outbox, PriceBook, QuoteBundle, QuoteRow, Reminder
from app.planner.loop import audit, resume, save_state
from app.planner.state import CaseState
from app.pricing.repo import append_gold_rate
from app.pricing.types import KARATS
from app.tools.impl import GoldRateIn, get_gold_rate

from .deps import CtxDep, Jeweller, JewellerDep
from .views import attention_view, conversation, quote_detail, trace

router = APIRouter()


def _summary(spec: dict | None) -> str:
    """'18K rose gold ring' from a stored spec snapshot, for the queue list."""
    g = lambda k: ((spec or {}).get(k) or {}).get("value")  # noqa: E731
    bits = [f"{g('karat')}K" if g("karat") else None, g("colour"), "gold" if g("metal") in (None, "gold") else g("metal"),
            g("piece_type")]
    return " ".join(str(b) for b in bits if b) or "Custom piece"


def _first_message(ctx, case_id: str) -> str:
    from app.db.models import Inbox
    m = ctx.session.query(Inbox).filter_by(case_id=case_id).order_by(Inbox.id).first()
    return (m.body[:140] + ("…" if len(m.body) > 140 else "")) if m else ""


@router.get("/queue")
def queue(ctx=CtxDep, who: Jeweller = JewellerDep):
    pending = ctx.session.query(QuoteRow).filter_by(status="pending_approval").order_by(QuoteRow.created_at).all()
    bundles = {b.custom_quote_id: b for b in ctx.session.query(QuoteBundle).filter_by(status="pending")}
    hidden = {b.stock_quote_id for b in bundles.values()}  # a bundle is ONE decision: it is listed once, under its custom quote
    pending = [q for q in pending if q.id not in hidden]
    attention = ctx.session.query(Case).filter(Case.status == "needs_attention").all()
    due = ctx.session.query(Reminder).filter_by(status="due").all()
    return {
        "reminders": [{"reminder_id": r.id, "quote_id": r.quote_id, "case_id": r.case_id, "draft": r.draft_body}
                      for r in due],
        "pending": [{"quote_id": q.id, "case_id": q.case_id, "version": q.version, "kind": q.kind,
                     "total_low": q.quote_json["total_low"], "total_high": q.quote_json["total_high"],
                     "flags": q.flags_json or [], "created_at": q.created_at.isoformat(),
                     "summary": _summary(q.spec_json), "request": _first_message(ctx, q.case_id),
                     "has_photo": bool(((q.spec_json or {}).get("reference_images"))),
                     "bundle": _bundle_row(ctx, bundles[q.id]) if q.id in bundles else None} for q in pending],
        "needs_attention": [attention_view(ctx, c) for c in attention],
    }


def _bundle_row(ctx, b: QuoteBundle) -> dict:
    stock = ctx.session.get(QuoteRow, b.stock_quote_id)
    karats = b.stock_sku == "karats"
    piece = None if karats else ctx.session.query(PriceBook).filter(PriceBook.sku == b.stock_sku).first()
    name = f"{stock.quote_json['karat']}K" if karats and stock else (piece.name_en if piece else b.stock_sku)
    return {"id": b.id, "kind": "karats" if karats else "custom_stock", "stock_quote_id": b.stock_quote_id, "stock_sku": b.stock_sku,
            "stock_name": name, "stock_total": stock.quote_json["total_low"] if stock else None}


class DecideBody(BaseModel):
    approve: list[str] = []  # any of "custom", "stock"; the rest are rejected
    acknowledged: list[str] = []
    reject_reason: str | None = None
    quote_id: str | None = None  # the quote the jeweller is looking at: the response shows THAT quote, not always the custom one


@router.post("/bundles/{bundle_id}/decide")
def decide(bundle_id: str, body: DecideBody, ctx=CtxDep, who: Jeweller = JewellerDep):
    """Approve one, both or neither of a bundle's two quotes in one step, then let the case carry on (send what was approved)."""
    b = ctx.session.get(QuoteBundle, bundle_id)
    if b is None:
        raise HTTPException(404, "Unknown bundle.")
    try:
        decide_bundle(ctx.session, bundle_id, who.name, ctx.now(), approve=body.approve, acknowledged=body.acknowledged,
                      reject_reason=body.reject_reason)
    except ApprovalError as e:
        raise HTTPException(409, str(e))
    state = resume(ctx, b.case_id)  # sends whichever were approved
    shown = body.quote_id if body.quote_id in (b.custom_quote_id, b.stock_quote_id) else b.custom_quote_id
    row = ctx.session.get(QuoteRow, shown)
    ctx.session.refresh(row)
    return {**quote_detail(ctx, row), "case_outcome": state.outcome, "escalation": state.escalation}


HISTORY_STATUSES = ("approved", "sent", "accepted", "rejected", "customer_declined", "superseded")


@router.get("/history")
def history(status: str | None = None, limit: int = 200, ctx=CtxDep, who: Jeweller = JewellerDep):
    """Every quote that has left the approval queue (decided, sent, accepted, rejected or replaced by a newer version), newest
    first. Pending approvals stay on the Approvals page."""
    if status is not None and status not in HISTORY_STATUSES:
        raise HTTPException(422, f"status must be one of {', '.join(HISTORY_STATUSES)}.")
    base = ctx.session.query(QuoteRow).filter(QuoteRow.status.in_(HISTORY_STATUSES))
    counts = {s: base.filter(QuoteRow.status == s).count() for s in HISTORY_STATUSES}
    rows = base.filter(QuoteRow.status == status) if status else base
    rows = sorted(rows.all(), key=lambda q: q.approved_at or q.created_at, reverse=True)[: max(1, min(limit, 500))]
    return {"counts": counts, "items": [
        {"quote_id": q.id, "case_id": q.case_id, "version": q.version, "kind": q.kind, "status": q.status,
         "total_low": q.quote_json["total_low"], "total_high": q.quote_json["total_high"], "summary": _summary(q.spec_json),
         "date": (q.approved_at or q.created_at).isoformat(), "created_at": q.created_at.isoformat(),
         "decided_by": q.approved_by, "rejected_reason": q.rejected_reason, "supersedes": q.supersedes,
         "option": (lambda b: option_of(b, q.id) if b else None)(bundle_of(ctx.session, q.id))} for q in rows]}


def _row(ctx, quote_id: str) -> QuoteRow:
    row = ctx.session.get(QuoteRow, quote_id)
    if row is None:
        raise HTTPException(404, "Unknown quote.")
    return row


@router.get("/quotes/{quote_id}")
def get_quote(quote_id: str, ctx=CtxDep, who: Jeweller = JewellerDep):
    return quote_detail(ctx, _row(ctx, quote_id))


@router.post("/quotes/{quote_id}/photo-check")
def check_quote_photo(quote_id: str, ctx=CtxDep, who: Jeweller = JewellerDep):
    row = _row(ctx, quote_id)
    if not row.spec_json:
        raise HTTPException(409, "This quote has no stored reference photo.")
    spec = Spec.model_validate(row.spec_json)
    if not spec.reference_images:
        raise HTTPException(409, "This quote has no stored reference photo.")

    image_path = Path(spec.reference_images[0]).resolve()
    upload_root = (ctx.media_dir / "uploads").resolve()
    if not image_path.is_relative_to(upload_root):
        raise HTTPException(404, "The stored reference photo is unavailable.")
    try:
        image = image_path.read_bytes()
    except OSError as e:
        raise HTTPException(404, "The stored reference photo is unavailable.") from e

    photo = analyze_photo(image)
    if photo.available and ctx.llm is not None:
        cross_check_photo(photo, image, ctx.llm, [])
    elif photo.available:
        photo.annotations.clear()
        photo.warnings.append("The vision model is unavailable; photo annotations are hidden.")
    spec.photo = photo
    row.spec_json = spec.model_dump(mode="json")
    ctx.session.flush()
    return quote_detail(ctx, row)


@router.post("/quotes/{quote_id}/edit")
def edit(quote_id: str, edits: QuoteEdits, ctx=CtxDep, who: Jeweller = JewellerDep):
    row = _row(ctx, quote_id)
    case = ctx.session.get(Case, row.case_id)
    state = (case.state_json if case else None) or {}
    if state.get("approval_followup_pending") and state.get("approval_followup_quote_id") == row.id:
        raise HTTPException(409, "Wait for the customer to reply before re-pricing this quote.")
    try:
        new = edit_quote(ctx, quote_id, who.name, edits)
    except ApprovalError as e:
        raise HTTPException(409, str(e))
    return quote_detail(ctx, new)


class ApproveBody(BaseModel):
    acknowledged: list[str] = []


class FollowupBody(BaseModel):
    instruction: str = Field(min_length=1, max_length=1200)


@router.post("/quotes/{quote_id}/follow-up")
def follow_up_quote(quote_id: str, body: FollowupBody, ctx=CtxDep, who: Jeweller = JewellerDep):
    row = _row(ctx, quote_id)
    if row.status != "pending_approval":
        raise HTTPException(409, f"Quote {quote_id} is {row.status}, not pending approval.")
    if in_bundle(ctx.session, quote_id):
        raise HTTPException(409, "Send a follow-up from the bundle decision instead.")
    case = ctx.session.get(Case, row.case_id)
    if case is None:
        raise HTTPException(404, "Unknown customer request.")
    state = CaseState.model_validate(case.state_json or {})
    if state.quote_id != row.id:
        raise HTTPException(409, "Only the current quote can receive a follow-up.")
    if state.approval_followup_pending:
        raise HTTPException(409, "A customer follow-up is already waiting for a reply.")
    instruction = body.instruction.strip()
    if not instruction:
        raise HTTPException(422, "Enter an instruction for the chat agent.")
    try:
        message = draft_customer_message(ctx, row, instruction, conversation(ctx, row.case_id))
    except FollowupNumberCheckError as e:
        return JSONResponse(status_code=409, content={"detail": str(e)})
    except FollowupError as e:
        raise HTTPException(503, str(e)) from e

    sent_at = ctx.now()
    state.start_approval_followup(row.id, instruction, message, sent_at)
    ctx.session.add(Outbox(case_id=row.case_id, quote_id=row.id, channel="chat", kind="question",
                           language=case.language, body=message, sent_at=sent_at))
    audit(ctx, state, "send_followup", "jeweller", "jeweller requested a customer follow-up",
          {"instruction": instruction}, {"message": message}, 1.0, 0)
    state.approval_followup_pending = True
    state.approval_followup_quote_id = row.id
    state.approval_followup_instruction = instruction
    state.waiting = "customer"
    save_state(ctx, case, state)
    return quote_detail(ctx, row)


@router.post("/quotes/{quote_id}/approve")
def approve_quote(quote_id: str, body: ApproveBody | None = Body(None), ctx=CtxDep, who: Jeweller = JewellerDep):
    row = _row(ctx, quote_id)
    try:
        approve(ctx.session, quote_id, who.name, ctx.now(), (body.acknowledged if body else []))
    except ApprovalError as e:
        raise HTTPException(409, str(e))
    state = resume(ctx, row.case_id)  # sends the quote, opens the job ticket, starts the rate watch
    ctx.session.refresh(row)
    return {**quote_detail(ctx, row), "case_outcome": state.outcome, "escalation": state.escalation}


class RejectBody(BaseModel):
    reason: str = ""


@router.post("/quotes/{quote_id}/reject")
def reject_quote(quote_id: str, body: RejectBody = Body(...), ctx=CtxDep, who: Jeweller = JewellerDep):
    row = _row(ctx, quote_id)
    try:
        reject(ctx.session, quote_id, who.name, body.reason, ctx.now())
    except ApprovalError as e:
        raise HTTPException(409, str(e))
    case = ctx.session.get(Case, row.case_id)
    if case is not None:
        state = CaseState.model_validate(case.state_json or {})
        if state.approval_followup_quote_id == row.id:
            state.finish_approval_followup(row.id, "jeweller_rejected", ctx.now())
            state.approval_followup_pending = False
            state.approval_followup_quote_id = None
            state.approval_followup_instruction = None
            save_state(ctx, case, state)
    resume(ctx, row.case_id)
    ctx.session.refresh(row)
    return quote_detail(ctx, row)


@router.get("/rates")
def rates(ctx=CtxDep, who: Jeweller = JewellerDep):
    return get_gold_rate(ctx, GoldRateIn()).model_dump(mode="json")


class RateBody(BaseModel):
    karat: int
    rate_aed_per_g: Decimal
    note: str | None = None


@router.post("/rates")
def add_rate(body: RateBody, ctx=CtxDep, who: Jeweller = JewellerDep):
    """Append to the gold rate log (never edits history), then re-price watched quotes (step 6)."""
    if body.karat not in KARATS:
        raise HTTPException(422, f"Karat must be one of {KARATS}.")
    if body.rate_aed_per_g <= 0:
        raise HTTPException(422, "Rate must be positive.")
    row = append_gold_rate(ctx.session, body.karat, body.rate_aed_per_g, effective_at=ctx.now(), source="manual",
                           entered_by=who.name, note=body.note)
    repriced = []
    try:
        from app.watcher.reprice import check_rate_watches
        repriced = check_rate_watches(ctx)
    except ImportError:
        pass
    resumed = []
    for case in ctx.session.query(Case).filter(Case.status.in_(("needs_attention", "waiting_jeweller"))).all():
        state = case.state_json or {}
        if (state.get("price_failure") and not state.get("finished")
                and state.get("escalation") in (None, "stock_price_pending")):
            resume(ctx, case.id)  # the missing rate was what they were waiting for
            resumed.append(case.id)
    return {"rate": row.model_dump(mode="json"), "repriced": repriced, "resumed": resumed}


@router.get("/cases/{case_id}/trace")
def get_trace(case_id: str, ctx=CtxDep, who: Jeweller = JewellerDep):
    if ctx.session.get(Case, case_id) is None:
        raise HTTPException(404, "Unknown case.")
    return {"case_id": case_id, "steps": trace(ctx, case_id)}


@router.get("/uploads/{name}")
def upload(name: str, ctx=CtxDep, who: Jeweller = JewellerDep):
    """The customer's reference photo, for the jeweller only."""
    root = (ctx.media_dir / "uploads").resolve()
    name = name.replace("\\", "/").rsplit("/", 1)[-1]  # a stored Windows path (var\\media\\uploads\\x.jpg) reaches here whole
    target = (root / name).resolve()
    if root not in target.parents or not target.is_file():
        raise HTTPException(404, "Not found.")
    return FileResponse(target)


@router.post("/reminders/{reminder_id}/send")
def send_reminder_route(reminder_id: int, ctx=CtxDep, who: Jeweller = JewellerDep):
    from app.watcher.reprice import send_reminder
    try:
        return {"sent": send_reminder(ctx, reminder_id, who.name)}
    except ValueError as e:
        raise HTTPException(409, str(e))


@router.post("/reminders/{reminder_id}/dismiss")
def dismiss_reminder(reminder_id: int, ctx=CtxDep, who: Jeweller = JewellerDep):
    r = ctx.session.get(Reminder, reminder_id)
    if r is None or r.status != "due":
        raise HTTPException(409, "That reminder is not waiting to be sent.")
    r.status = "dismissed"
    return {"dismissed": reminder_id}


@router.post("/maintenance/run")
def run_now(ctx=CtxDep, who: Jeweller = JewellerDep):
    """Re-price watched quotes, draft due reminders and purge expired personal data now."""
    from app.maintenance import run_maintenance
    return run_maintenance(ctx)
