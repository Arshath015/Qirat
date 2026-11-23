"""Tools for the stock-or-custom branch (see app/planner/stock_choice.py). Registered alongside the ten core tools.

The customer-facing wording is template text (no digits) passed through the usual ``speak``/number-check path; every price comes
from the pricing engine, and nothing is sent to the customer unless the jeweller approved it (send_bundle goes through send_quote,
which refuses anything not approved).
"""
from __future__ import annotations

from pydantic import BaseModel

from app.approval.bundle import create_bundle, quote_ids
from app.approval.service import ApprovalError
from app.db.models import Outbox, QuoteBundle, QuoteRow
from app.spec.schema import Spec

from .core import ToolContext, tool
from .impl import ApprovalIn, PriceQuoteIn, SendIn, price_quote, request_approval, send_quote


# ---------------------------------------------------------------- the questions to the customer
class StockQuestionIn(BaseModel):
    case_id: str
    language: str = "en"
    customer_said: str | None = None


class StockQuestionOut(BaseModel):
    message: str
    composed_by: str | None = None
    confidence: float | None = None


def _say(ctx: ToolContext, inp: StockQuestionIn, template: str, kind: str, purpose: str) -> StockQuestionOut:
    from app.messages.speak import speak
    composed = speak(ctx, template, inp.language, purpose=purpose, customer_said=inp.customer_said)
    ctx.session.add(Outbox(case_id=inp.case_id, channel="chat", kind=kind, language=inp.language, body=composed.text,
                           sent_at=ctx.now()))
    ctx.session.flush()
    return StockQuestionOut(message=composed.text, composed_by=composed.by)


@tool("offer_stock_choice", "Ask the customer: stock options, a custom quote, or both (a three-way choice).", StockQuestionIn)
def offer_stock_choice(ctx: ToolContext, inp: StockQuestionIn) -> StockQuestionOut:
    return _say(ctx, inp, "ask_stock_choice", "question", "ask whether they want stock options, a custom quote, or both")


@tool("show_stock_options", "Show the customer the closest stock pieces (photo and exact price) and ask which one.", StockQuestionIn)
def show_stock_options(ctx: ToolContext, inp: StockQuestionIn) -> StockQuestionOut:
    return _say(ctx, inp, "stock_options_intro", "stock_options", "present the closest stock pieces and ask which one they want")


# ---------------------------------------------------------------- pricing both
class PriceBundleIn(BaseModel):
    case_id: str
    spec: Spec
    sku: str | None = None  # the stock piece the customer picked


class PriceBundleOut(BaseModel):
    status: str  # ok | failed
    bundle_id: str | None = None
    custom_quote_id: str | None = None
    stock_quote_id: str | None = None
    error: str | None = None
    confidence: float | None = None


@tool("price_bundle", "Price the custom piece AND the picked stock piece, and tie them into one bundle for the jeweller.",
      PriceBundleIn)
def price_bundle(ctx: ToolContext, inp: PriceBundleIn) -> PriceBundleOut:
    if not inp.sku:
        return PriceBundleOut(status="failed", error="No stock piece was picked.")
    custom = price_quote(ctx, PriceQuoteIn(case_id=inp.case_id, spec=inp.spec, sku=None))
    if custom.status != "ok":
        return PriceBundleOut(status="failed", error=f"custom option: {custom.error}")
    # the second quote must not supersede the first: both stay open for the jeweller
    stock = price_quote(ctx, PriceQuoteIn(case_id=inp.case_id, spec=inp.spec, sku=inp.sku, supersede_open=False))
    if stock.status != "ok":
        ctx.session.get(QuoteRow, custom.quote_id).status = "superseded"  # do not leave half a bundle in the queue
        return PriceBundleOut(status="failed", error=f"stock option {inp.sku}: {stock.error}")
    for qid, flag in ((custom.quote_id, "bundle:custom"), (stock.quote_id, "bundle:stock")):
        row = ctx.session.get(QuoteRow, qid)
        row.flags_json = [*(row.flags_json or []), flag]
    b = create_bundle(ctx.session, ctx.now(), case_id=inp.case_id, custom_quote_id=custom.quote_id,
                      stock_quote_id=stock.quote_id, stock_sku=inp.sku)
    return PriceBundleOut(status="ok", bundle_id=b.id, custom_quote_id=custom.quote_id, stock_quote_id=stock.quote_id)


class PriceKaratsIn(BaseModel):
    case_id: str
    spec: Spec


@tool("price_karats", "Price the same custom piece in each of two karats the customer asked to compare, tied into one bundle.",
      PriceKaratsIn)
def price_karats(ctx: ToolContext, inp: PriceKaratsIn) -> PriceBundleOut:
    from app.approval.bundle import KARATS_KIND
    from app.spec.schema import Attr, Source
    karats = list(inp.spec.karat_options)[:2]
    if len(karats) != 2:
        return PriceBundleOut(status="failed", error="Two karats are needed to compare.")
    made: list[str] = []
    for i, k in enumerate(karats):
        spec = inp.spec.model_copy(deep=True)
        spec.karat = Attr(value=k, confidence=1.0, source=Source.CUSTOMER_ANSWER)
        spec.karat_options, spec.karat_candidates = [], []
        spec.refresh()  # the flags follow the karat now chosen for THIS option (no leftover "unconfirmed karat")
        out = price_quote(ctx, PriceQuoteIn(case_id=inp.case_id, spec=spec, sku=None, supersede_open=(i == 0)))
        if out.status != "ok":
            for qid in made:
                ctx.session.get(QuoteRow, qid).status = "superseded"  # never leave half a pair in the queue
            return PriceBundleOut(status="failed", error=f"{k}K option: {out.error}")
        made.append(out.quote_id)
    for qid, flag in zip(made, ("bundle:custom", "bundle:stock")):
        row = ctx.session.get(QuoteRow, qid)
        row.flags_json = [*(row.flags_json or []), flag]
    b = create_bundle(ctx.session, ctx.now(), case_id=inp.case_id, custom_quote_id=made[0], stock_quote_id=made[1],
                      stock_sku=KARATS_KIND)
    return PriceBundleOut(status="ok", bundle_id=b.id, custom_quote_id=made[0], stock_quote_id=made[1])


# ---------------------------------------------------------------- approval and sending
class BundleIn(BaseModel):
    bundle_id: str
    language: str = "en"
    customer_said: str | None = None


class BundleApprovalOut(BaseModel):
    bundle_id: str
    quote_ids: list[str]
    confidence: float | None = None


def _bundle(ctx: ToolContext, bundle_id: str) -> QuoteBundle:
    b = ctx.session.get(QuoteBundle, bundle_id)
    if b is None:
        raise ApprovalError(f"Unknown bundle {bundle_id}.")
    return b


@tool("request_bundle_approval", "Put both quotes of the bundle in the jeweller's queue. Nothing is sent until they are decided.",
      BundleIn)
def request_bundle_approval(ctx: ToolContext, inp: BundleIn) -> BundleApprovalOut:
    from app.messages.speak import speak
    b = _bundle(ctx, inp.bundle_id)
    ids = list(quote_ids(b).values())
    for qid in ids:
        request_approval(ctx, ApprovalIn(quote_id=qid))
    composed = speak(ctx, "awaiting_approval", inp.language, purpose="tell the customer the jeweller is checking their quote")
    ctx.session.add(Outbox(case_id=b.case_id, channel="chat", kind="status", language=inp.language, body=composed.text,
                           sent_at=ctx.now()))
    ctx.session.flush()
    return BundleApprovalOut(bundle_id=b.id, quote_ids=ids)


class SendBundleOut(BaseModel):
    sent: list[str]
    blocked: list[str] = []
    confidence: float | None = None


@tool("send_bundle", "Send whichever quotes of the bundle the jeweller approved (one or both), each with its PDF.", BundleIn)
def send_bundle(ctx: ToolContext, inp: BundleIn) -> SendBundleOut:
    from app.messages.speak import speak
    b = _bundle(ctx, inp.bundle_id)
    approved = [qid for qid in quote_ids(b).values() if (ctx.session.get(QuoteRow, qid) or QuoteRow()).status == "approved"]
    if len(approved) == 2:  # two options: say so once, then the two quotes (each is its own card the customer can accept)
        from app.approval.bundle import is_karats
        composed = speak(ctx, "bundle_intro_karats" if is_karats(b) else "bundle_intro", inp.language, purpose="introduce the two approved options",
                         customer_said=inp.customer_said)
        ctx.session.add(Outbox(case_id=b.case_id, channel="chat", kind="status", language=inp.language, body=composed.text,
                               sent_at=ctx.now()))
    sent, blocked = [], []
    for qid in approved:
        res = send_quote(ctx, SendIn(quote_id=qid, language=inp.language, customer_said=inp.customer_said))
        (sent if res.status == "sent" else blocked).append(qid)
    ctx.session.flush()
    return SendBundleOut(sent=sent, blocked=blocked)
