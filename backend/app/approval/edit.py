"""Jeweller edits. An edit never mutates a quote in place: it re-prices through the pricing engine and
creates a new version that supersedes the old one, which then needs its own approval.

Editable: stock piece vs custom, confirmed weight, making charge, and spec fields (karat, colour, piece
type, ring size). Every edited spec field is recorded with source `jeweller_edit` and confidence 1.0.
"""
from __future__ import annotations

from decimal import Decimal

from pydantic import BaseModel

from app.approval.service import ApprovalError, in_bundle
from app.db.models import QuoteRow
from app.planner.loop import load_state, save_state
from app.spec.schema import CONF_ANSWER, KARATS, COLOURS, PIECE_TYPES, SizeSpec, Source, Spec
from app.tools.core import ToolContext, next_id
from app.tools.impl import apply_spec_notes, price_request_to_quote, spec_to_request
from app.pricing.types import PricingError

CUSTOM = "__custom__"


class QuoteEdits(BaseModel):
    sku: str | None = None  # a stock SKU, or "__custom__" to price as a custom piece; None keeps the current choice
    confirmed_weight_g: Decimal | None = None
    clear_confirmed_weight: bool = False
    making_override_aed: Decimal | None = None
    clear_making_override: bool = False
    karat: int | None = None
    colour: str | None = None
    piece_type: str | None = None
    ring_size: Decimal | None = None


def _patch_spec(spec: Spec, e: QuoteEdits) -> Spec:
    spec = spec.model_copy(deep=True)

    def put(attr, value):
        attr.value, attr.confidence, attr.source = value, CONF_ANSWER, Source.JEWELLER_EDIT

    if e.karat is not None:
        if e.karat not in KARATS:
            raise ApprovalError(f"Karat must be one of {KARATS}.")
        put(spec.karat, e.karat)
    if e.colour is not None:
        if e.colour not in COLOURS:
            raise ApprovalError(f"Colour must be one of {COLOURS}.")
        put(spec.colour, e.colour)
    if e.piece_type is not None:
        if e.piece_type not in PIECE_TYPES:
            raise ApprovalError(f"Piece type must be one of {PIECE_TYPES}.")
        put(spec.piece_type, e.piece_type)
    if e.ring_size is not None:
        put(spec.size, SizeSpec(kind="ring_size_ae", number=e.ring_size))
    spec.version += 1
    return spec.refresh()


def edit_quote(ctx: ToolContext, quote_id: str, user: str, edits: QuoteEdits) -> QuoteRow:
    old = ctx.session.get(QuoteRow, quote_id)
    if old is None:
        raise ApprovalError(f"Unknown quote {quote_id}.")
    if old.status not in ("draft", "pending_approval"):
        raise ApprovalError(f"Quote {quote_id} is {old.status}; only a quote awaiting approval can be edited.")
    if in_bundle(ctx.session, quote_id):
        raise ApprovalError(f"Quote {quote_id} belongs to a custom-and-stock bundle and cannot be edited on its own.")
    case, state = load_state(ctx, old.case_id)
    spec = _patch_spec(state.spec or Spec.model_validate(old.spec_json), edits)

    if edits.sku == CUSTOM:
        state.chosen_sku = None
        state.top_reliable = False  # do not fall back to the auto-picked stock piece
    elif edits.sku is not None:
        state.chosen_sku = edits.sku
    if edits.clear_confirmed_weight:
        state.confirmed_weight_g = None
    elif edits.confirmed_weight_g is not None:
        state.confirmed_weight_g = str(edits.confirmed_weight_g)
    if edits.clear_making_override:
        state.making_override_aed = None
    elif edits.making_override_aed is not None:
        state.making_override_aed = str(edits.making_override_aed)

    sku = state.chosen_sku or (state.top_sku if state.top_reliable else None)
    req = spec_to_request(spec, sku,
                          Decimal(state.confirmed_weight_g) if state.confirmed_weight_g else None,
                          Decimal(state.making_override_aed) if state.making_override_aed else None)
    try:
        quote, notes = price_request_to_quote(ctx, req)
    except PricingError as e:
        raise ApprovalError(f"Cannot re-price with these edits: {e}") from e

    now = ctx.now()
    old.status = "superseded"
    version = ctx.session.query(QuoteRow).filter(QuoteRow.case_id == old.case_id).count() + 1
    flags = [*spec.flags, *apply_spec_notes(quote, spec, notes), f"edited_by:{user}"]  # before the quote is serialised
    new = QuoteRow(
        id=next_id(ctx.session, QuoteRow, "Q", now), case_id=old.case_id, version=version, kind=quote.kind.value,
        status="pending_approval", quote_json=quote.model_dump(mode="json"), spec_json=spec.model_dump(mode="json"),
        request_json=req.model_dump(mode="json"), flags_json=flags,
        preview_json=old.preview_json, supersedes=old.id, created_at=now)
    ctx.session.add(new)
    state.spec, state.quote_id, state.quote_status = spec, new.id, "pending_approval"
    state.approval_requested = True
    save_state(ctx, case, state)
    ctx.session.flush()
    return new
