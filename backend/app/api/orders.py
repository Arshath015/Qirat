"""Workshop orders: the job tickets opened when a customer accepts a quote.

    GET /api/jeweller/orders                 every order, newest first, with the piece, price, customer's request and photo
    PUT /api/jeweller/orders/{id}/status     move an order along: open -> in_progress -> ready -> delivered

The customer is told when their piece is ready (or delivered) in the same chat.
"""
from __future__ import annotations

from decimal import Decimal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.api.catalog import catalog_url
from app.db.models import Case, Inbox, JobTicket, Outbox, PriceBook, QuoteRow

from .deps import CtxDep, Jeweller, JewellerDep

router = APIRouter()
STATUSES = ("open", "in_progress", "ready", "delivered")
LABELS = {"open": "New order", "in_progress": "In the workshop", "ready": "Ready", "delivered": "Delivered"}


class StatusBody(BaseModel):
    status: str


def _piece(spec: dict, quote: dict) -> str:
    def v(name):
        a = (spec or {}).get(name) or {}
        return a.get("value")
    colour, karat, piece = v("colour"), quote.get("karat") or v("karat"), v("piece_type") or "piece"
    return " ".join(str(x) for x in (f"{karat}K" if karat else None, f"{colour} gold" if colour else None, piece) if x)


def _view(ctx, t: JobTicket) -> dict:
    q = ctx.session.get(QuoteRow, t.quote_id)
    quote = q.quote_json if q else {}
    case = ctx.session.get(Case, t.case_id)
    first = ctx.session.query(Inbox).filter_by(case_id=t.case_id).order_by(Inbox.id).first()
    sku = quote.get("sku")
    stock = ctx.session.query(PriceBook).filter(PriceBook.sku == sku).first() if sku else None
    low, high = quote.get("total_low"), quote.get("total_high")
    return {"id": t.id, "case_id": t.case_id, "quote_id": t.quote_id, "status": t.status, "status_label": LABELS.get(t.status, t.status),
            "created_at": t.created_at.isoformat() if t.created_at else None,
            "piece": stock.name_en if stock and stock.name_en else _piece(t.spec_json or {}, quote), "sku": sku,
            "kind": "stock" if sku else "custom", "summary": _piece(t.spec_json or {}, quote),
            "total_low": low, "total_high": high, "weight_g": str(t.target_weight_g) if t.target_weight_g is not None else None,
            "request": first.body if first else "", "language": case.language if case else "en",
            "image_url": catalog_url(stock.image_path) if stock else None, "has_photo": bool((t.reference_images_json or [])),
            "notes": t.notes}


@router.get("/orders")
def list_orders(ctx=CtxDep, who: Jeweller = JewellerDep):
    rows = ctx.session.query(JobTicket).order_by(JobTicket.created_at.desc(), JobTicket.id.desc()).all()
    items = [_view(ctx, t) for t in rows]
    counts = {s: sum(1 for i in items if i["status"] == s) for s in STATUSES}
    value = sum((Decimal(i["total_low"]) for i in items if i["total_low"] and i["status"] != "delivered"), Decimal("0"))
    return {"items": items, "counts": counts, "open_value_aed": str(value)}


@router.put("/orders/{ticket_id}/status")
def set_status(ticket_id: str, body: StatusBody, ctx=CtxDep, who: Jeweller = JewellerDep):
    if body.status not in STATUSES:
        raise HTTPException(422, f"status must be one of {', '.join(STATUSES)}.")
    t = ctx.session.get(JobTicket, ticket_id)
    if t is None:
        raise HTTPException(404, "Unknown order.")
    before = t.status
    t.status = body.status
    t.notes = ((t.notes or "") + f" [{LABELS[before]} -> {LABELS[body.status]} by {who.name}]").strip()
    if body.status != before and body.status in ("ready", "delivered"):  # the customer hears about it in their chat
        from app.messages import templates as T
        case = ctx.session.get(Case, t.case_id)
        lang = case.language if case and case.language in T.TEMPLATES else "en"
        name = "order_ready" if body.status == "ready" else "order_delivered"
        ctx.session.add(Outbox(case_id=t.case_id, channel="chat", kind="status", language=lang,
                               body=T.render(name, lang, ref=t.id), sent_at=ctx.now()))
    ctx.session.flush()
    return _view(ctx, t)
