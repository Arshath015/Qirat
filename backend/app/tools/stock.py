"""Tools for the stock-or-custom branch (see app/planner/stock_choice.py). Registered alongside the ten core tools.

The customer-facing wording is template text (no digits) passed through the usual ``speak``/number-check path; every price comes
from the pricing engine, and nothing is sent to the customer unless the jeweller approved it (send_bundle goes through send_quote,
which refuses anything not approved).
"""
from __future__ import annotations

from decimal import Decimal

from pydantic import BaseModel, Field

from app.approval.bundle import create_bundle, quote_ids
from app.approval.service import ApprovalError
from app.db.models import Outbox, QuoteBundle, QuoteRow
from app.spec import rules
from app.spec.schema import Spec

from .core import ToolContext, tool
from .impl import ApprovalIn, PriceQuoteIn, SendIn, price_quote, request_approval, send_quote


# ---------------------------------------------------------------- the questions to the customer
class StockQuestionIn(BaseModel):
    case_id: str
    language: str = "en"
    customer_said: str | None = None
    more_available: bool = False
    browsing: bool = False
    spec: Spec | None = None
    stock_options: list[dict] = Field(default_factory=list)
    target_weight_g: str | None = None


class StockQuestionOut(BaseModel):
    message: str
    composed_by: str | None = None
    confidence: float | None = None


def _say(ctx: ToolContext, inp: StockQuestionIn, template: str, kind: str, purpose: str,
         *, acknowledgment: list[tuple[str, dict]] | None = None) -> StockQuestionOut:
    from app.messages.speak import speak, speak_many
    if acknowledgment:
        composed = speak_many(
            ctx, [*acknowledgment, (template, {})], inp.language, purpose=purpose,
            customer_said=inp.customer_said,
        )
    else:
        composed = speak(ctx, template, inp.language, purpose=purpose, customer_said=inp.customer_said)
    body = composed.text
    ctx.session.add(Outbox(case_id=inp.case_id, channel="chat", kind=kind, language=inp.language, body=body,
                           sent_at=ctx.now()))
    ctx.session.flush()
    return StockQuestionOut(message=body, composed_by=composed.by)


def _latest_customer_shared_ring_size(inp: StockQuestionIn) -> bool:
    if not inp.spec or not inp.spec.size.present or not inp.customer_said:
        return False
    piece_type = inp.spec.piece_type.value if inp.spec.piece_type.present else "ring"
    said_size = rules.extract_size(rules.prepare(inp.customer_said), piece_type)
    return bool(said_size and said_size.kind == inp.spec.size.value.kind
                and said_size.number == inp.spec.size.value.number)


def _latest_customer_shared_weight(inp: StockQuestionIn) -> bool:
    if not inp.target_weight_g or not inp.customer_said:
        return False
    latest_weight = rules.extract_target_weight_g(inp.customer_said)
    return latest_weight is not None and latest_weight == Decimal(inp.target_weight_g)


@tool("offer_stock_choice", "Ask the customer: stock options, a custom quote, or both (a three-way choice).", StockQuestionIn)
def offer_stock_choice(ctx: ToolContext, inp: StockQuestionIn) -> StockQuestionOut:
    acknowledgments: list[tuple[str, dict]] = []
    if _latest_customer_shared_ring_size(inp):
        acknowledgments.append(("stock_choice_size_noted", {}))
    if _latest_customer_shared_weight(inp):
        acknowledgments.append(("stock_choice_weight_noted", {"weight": Decimal(inp.target_weight_g)}))
    return _say(
        ctx, inp, "ask_stock_choice", "question",
        "ask whether they want stock options, a custom quote, or both",
        acknowledgment=acknowledgments or None,
    )


def _mismatch_note(ctx: ToolContext, inp: StockQuestionIn) -> None:
    """Before the pieces: say so when none of them is the karat or gold colour the customer asked for (the pieces are the closest
    in stock, not what was asked), and that a custom piece can be made exactly to their spec."""
    from app.messages import templates as T
    from app.pricing.repo import load_price_book
    from app.pricing.types import RowType
    if not inp.spec or not inp.stock_options:
        return
    spec = inp.spec
    wanted_karat = spec.karat.value if spec.karat.present else None
    wanted_colour = spec.colour.value if spec.colour.present else (spec.photo.metal_colour if spec.photo and spec.photo.available else None)
    if wanted_colour not in ("yellow", "white", "rose"):
        wanted_colour = None
    skus = {o["sku"] for o in inp.stock_options}
    pieces = [r for r in load_price_book(ctx.session) if r.row_type is RowType.STOCK_PIECE and r.sku in skus]
    if not pieces:
        return
    karats = sorted({p.karat for p in pieces if p.karat}, reverse=True)
    colours = sorted({p.colour for p in pieces if p.colour})
    karat_off = wanted_karat is not None and wanted_karat not in karats
    colour_off = wanted_colour is not None and wanted_colour not in colours
    # the centre stone's size: pieces whose main stone is far from the size asked for (3 carat asked, 0.3 offered)
    wc = spec.centre_stone()
    carat_note = None
    if wc is not None and wc.carat_each is not None and wc.type not in ("", "unknown"):
        mains = []
        rates = {r.id: r for r in load_price_book(ctx.session) if r.row_type is RowType.STONE_RATE}
        for p in pieces:
            best = max(p.stones, key=lambda x: (x.carat_each or 0) * x.count, default=None)
            if best is not None and best.carat_each is not None:
                mains.append(best.carat_each)
        if mains and all(not (wc.carat_each * 2 / 3 <= m <= wc.carat_each * 3 / 2) for m in mains):
            carat_note = (wc.carat_each, sorted(set(mains)), wc.type)
    if carat_note is not None:
        from decimal import Decimal as _D
        lang0 = inp.language if inp.language in T.TEMPLATES else "en"
        from app.tools.impl import _STONE_NAMES
        sep0 = " or " if lang0 == "en" else " أو "
        body0 = T.render("stock_note_carat", lang0, carat_value=_D(carat_note[0]), stone=_STONE_NAMES[lang0].get(carat_note[2], carat_note[2]),
                         stock_carats=sep0.join(T.format_number(c, lang0) for c in carat_note[1]))
        ctx.session.add(Outbox(case_id=inp.case_id, channel="chat", kind="status", language=inp.language, body=body0, sent_at=ctx.now()))
        ctx.session.flush()
    combination_off = (not (karat_off or colour_off) and wanted_karat is not None and wanted_colour is not None
                       and spec.colour.present
                       and not any(p.karat == wanted_karat and p.colour == wanted_colour for p in pieces))
    if combination_off:  # each is in stock, but no piece shown has both: say that, so a near match is never read as a match
        lang = inp.language if inp.language in T.TEMPLATES else "en"
        body = T.render("stock_note_combination", lang, karat_value=int(wanted_karat),
                        colour=T.COLOURS[lang].get(wanted_colour, wanted_colour))
        ctx.session.add(Outbox(case_id=inp.case_id, channel="chat", kind="status", language=inp.language, body=body,
                               sent_at=ctx.now()))
        ctx.session.flush()
    if not (karat_off or colour_off):
        return
    lang = inp.language if inp.language in T.TEMPLATES else "en"
    sep = " or " if lang == "en" else " أو "
    stock_karats = sep.join(f"{T.format_number(k, lang)}K" if lang == "en" else T.format_number(k, lang) for k in karats)
    stock_colours = sep.join(T.COLOURS[lang].get(c, c) for c in colours)
    slots = {"stock_karats": stock_karats, "stock_colours": stock_colours}
    if karat_off:
        slots["karat_value"] = int(wanted_karat)
    if colour_off:
        slots["colour"] = T.COLOURS[lang].get(wanted_colour, wanted_colour)
    name = "stock_note_both" if karat_off and colour_off else "stock_note_karat" if karat_off else "stock_note_colour"
    body = T.render(name, lang, **slots)  # fixed text: what is said about the stock must be exactly what the code knows
    ctx.session.add(Outbox(case_id=inp.case_id, channel="chat", kind="status", language=inp.language, body=body, sent_at=ctx.now()))
    ctx.session.flush()


@tool("show_stock_options", "Show the customer the closest stock pieces (photo and exact price) and ask which one.", StockQuestionIn)
def show_stock_options(ctx: ToolContext, inp: StockQuestionIn) -> StockQuestionOut:
    _mismatch_note(ctx, inp)
    if any(option.get("total") is None for option in inp.stock_options):
        # fixed words: nothing may suggest there is a price where today's rate has not been entered
        from app.messages import templates as T
        lang = inp.language if inp.language in T.TEMPLATES else "en"
        body = T.render("stock_browse_unpriced_intro", lang)
        ctx.session.add(Outbox(case_id=inp.case_id, channel="chat", kind="stock_options", language=inp.language, body=body,
                               sent_at=ctx.now()))
        ctx.session.flush()
        return StockQuestionOut(message=body, composed_by="template")
    if inp.browsing:
        template = "stock_browse_more_intro" if inp.more_available else "stock_browse_intro"
    else:
        template = "stock_options_more_intro" if inp.more_available else "stock_options_intro"
    return _say(ctx, inp, template, "stock_options", "present the closest stock pieces and ask which one they want")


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


# ---------------------------------------------------------------- read-back before a custom quote
class ConfirmIn(BaseModel):
    case_id: str
    spec: Spec
    language: str = "en"
    customer_said: str | None = None


class ConfirmOut(BaseModel):
    message: str
    composed_by: str | None = None
    confidence: float | None = None


def _summary(spec: Spec, lang: str) -> str:
    """The details the quote will be built on, as one phrase made by code (every number formatted by code)."""
    from app.messages import templates as T
    from app.tools.impl import _STONE_NAMES
    n = lambda v: T.format_number(v, lang)  # noqa: E731
    piece = T.PIECES[lang].get(spec.piece_type.value or "other", T.PIECES[lang]["other"])
    colour = T.COLOURS[lang].get(spec.colour.value, spec.colour.value) if spec.colour.present else None
    if spec.karat_options:
        sep = " and " if lang == "en" else " و"
        karat = sep.join((f"{n(k)}K" if lang == "en" else n(k)) for k in spec.karat_options)
    else:
        karat = (f"{n(spec.karat.value)}K" if lang == "en" else n(spec.karat.value)) if spec.karat.present else None
    centre = spec.centre_stone()
    if lang == "en":
        if spec.karat_options:
            head = " ".join(x for x in (f"{colour} gold" if colour else "gold", piece, f"in {karat}") if x)
        else:
            head = " ".join(x for x in (karat, f"{colour} gold" if colour else "gold", piece) if x)
        first = ("" if spec.karat_options else (karat or "")) or (colour or piece or "x")
        first = first.lower()
        article = "an" if (first[:2] in ("18", "11", "8") or first[0] in "aeiou" or first[:2] == "8k") else "a"
        text = f"{article} {head}"
        if centre is not None and centre.type not in ("", "unknown"):
            ct = f"{n(centre.carat_each)} carat " if centre.carat_each is not None else ""
            text += f" with a {ct}{_STONE_NAMES['en'].get(centre.type, centre.type)}"
            if centre.carat_each is None and spec.carat_deferred:
                text += " (its size matched to your photo by the jeweller)"
        extras = []
        side = spec.claimed_side_stones()
        if side:
            s0, total = side[0], sum(x.count for x in side)
            word = _STONE_NAMES["en"].get(s0.type, "stone") + ("" if total == 1 else "s")
            extras.append(f"plus {n(total)} side {word}" + (f" of {n(s0.carat_each)} carat each" if s0.carat_each is not None else ""))
        if spec.based_on_name:
            extras.append(f"made like our {spec.based_on_name}")
        if spec.engraving.present:
            extras.append(f'with the engraving "{spec.engraving.value}"')
        if spec.style_notes.present and spec.style_notes.source and spec.style_notes.source.value == "customer_modification":
            extras.append(f'and a note for the jeweller: "{spec.style_notes.value}"')
        if piece in ("ring", "bangle") and spec.size.present:
            extras.append(f"in size {n(spec.size.value.number)}")
        elif piece in ("ring", "bangle") and spec.size_deferred:
            extras.append("size to be decided later")
        return text + "".join(f", {e}" for e in extras)
    head = " ".join(x for x in (piece, f"من الذهب {colour}" if colour else "من الذهب", f"عيار {karat}" if karat else None) if x)
    parts = [head]
    if centre is not None and centre.type not in ("", "unknown"):
        ct = f" {n(centre.carat_each)} قيراط" if centre.carat_each is not None else ""
        parts.append(f"بحجر {_STONE_NAMES['ar'].get(centre.type, centre.type)}{ct}")
    if spec.based_on_name:
        parts.append(f"على غرار {spec.based_on_name}")
    if spec.engraving.present:
        parts.append(f'مع نقش "{spec.engraving.value}"')
    if piece in ("خاتم", "إسورة") and spec.size.present:
        parts.append(f"مقاس {n(spec.size.value.number)}")
    return "، ".join(parts)


@tool("confirm_details", "Read the gathered details (and the budget) back to the customer before a custom quote is prepared.", ConfirmIn)
def confirm_details(ctx: ToolContext, inp: ConfirmIn) -> ConfirmOut:
    """Word for word from the templates (a few phrasings, chosen by the case), never through the wording model: it once told a
    customer 'the second option is priced at AED 10,000' when 10,000 was their budget. What is read back must be exactly what is known."""
    from decimal import Decimal
    from app.messages import templates as T
    lang = inp.language if inp.language in T.TEMPLATES else "en"
    variant = ("", "_b", "_c")[sum(ord(c) for c in inp.case_id) % 3]
    summary = _summary(inp.spec, lang)
    if inp.spec.budget_aed.present:
        scope = " per piece" if inp.spec.budget_scope == "per_piece" and lang == "en" else (
            " لكل قطعة" if inp.spec.budget_scope == "per_piece" else "")
        body = T.render("readback_budget" + variant, lang, summary=summary,
                        budget=Decimal(str(inp.spec.budget_aed.value)), budget_scope=scope)
    else:
        body = T.render("readback" + variant, lang, summary=summary)
    ctx.session.add(Outbox(case_id=inp.case_id, channel="chat", kind="question", language=inp.language, body=body, sent_at=ctx.now()))
    ctx.session.flush()
    return ConfirmOut(message=body)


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
        res = send_quote(ctx, SendIn(quote_id=qid, language=inp.language, customer_said=None))  # (the last words were a piece's name)
        (sent if res.status == "sent" else blocked).append(qid)
    ctx.session.flush()
    return SendBundleOut(sent=sent, blocked=blocked)
