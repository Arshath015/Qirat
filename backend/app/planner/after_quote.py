"""The conversation after a quote has reached the customer, before they decide.

The chat stays open. A question is answered; a change ("make the stone smaller", "what if it were white gold?") is recorded and
priced as a NEW version that goes to the jeweller like any other quote. Nothing here sends or changes a price: the only way a new
figure reaches the customer is through the jeweller's approval.

    the quote already sent stays acceptable until the revised one is approved and sent, so asking never costs the customer
    the offer in hand; accepting the earlier one withdraws the revision, and a rejected revision leaves the earlier one standing

Accepting is never read from free text: the order follows the customer's own Accept button.
"""
from __future__ import annotations

import re
from datetime import timedelta
from decimal import Decimal

from app.db.models import Case, QuoteRow, RateWatch, Reminder
from app.messages import templates as T
from app.numcheck.format import format_number
from app.pricing.suggest import CARAT_OPTIONS_SHORT
from app.spec import rules
from app.spec.extract import apply_corrections
from app.spec.schema import CONF_ANSWER, KARATS, Source, Spec
from app.tools.core import ToolContext

from . import confirm, guard, stock_choice
from .state import CaseState

_DESIGN_FIELDS = ("piece_type", "karat", "colour", "size", "engraving")
_SMALLER = re.compile(r"\b(?:smaller|small(?:er)? one|reduce|less carat|lighter)\b|اصغر|صغر|اقل حجم")
_BIGGER = re.compile(r"\b(?:bigger|larger|increase)\b|اكبر|كبر")
_CHEAPER = re.compile(r"\b(?:cheaper|less expensive|too (?:expensive|much|high|pricey)|over (?:my )?budget|lower (?:the )?price|reduce the price)\b"
                      r"|ارخص|غالي|السعر عالي|اقل سعر")
_STONE_WORD = re.compile(r"\b(?:stone|diamond|ruby|sapphire|emerald|pearl|carat)\b|حجر|الماس|ياقوت|زمرد|لؤلؤ|قيراط")
_NO_STONE = re.compile(r"\b(?:without|remove|no|drop|take out)\s+(?:the\s+|a\s+|any\s+)?(?:centre\s+|center\s+)?(?:stones?|diamonds?|ruby|sapphire|emerald|pearl)\b"
                       r"|بدون (?:حجر|احجار|الماس|فص)|شيل (?:الحجر|الالماس)")
_WANTS_CHANGE = re.compile(r"\b(?:change|modify|tweak|adjust|different|instead|switch|make it|redo|edit|update)\b|تغيير|غير|بدل|عدل")
_ACCEPTS = re.compile(r"\b(?:i(?:'ll| will)? take it|accept|go ahead|proceed|confirm (?:the )?order|book it|i want it|let'?s do (?:it|this)|order it)\b"
                      r"|موافق|اقبل|اعتمد|ابغاه|اريده|توكل")
_DECLINES = re.compile(r"\b(?:no thanks|not interested|cancel|forget it|i'?ll pass|decline)\b|لا شكرا|الغاء|ما ابغي")
_VAT = re.compile(r"\b(?:vat|tax(?:es)?|inclusive|all in)\b|الضريبه|ضريبه")
_PROCESS = re.compile(r"\b(?:how long|how soon|when|timeline|timeframe|ready|delivery time|process|next step|deposit)\b|متي|كم يستغرق|الخطوه")
_DETAILS = re.compile(r"\b(?:what (?:did|have) (?:i|you)|summar|recap|details|which (?:karat|gold|stone))\b|التفاصيل|ملخص")
_RATE = re.compile(r"\b(?:gold rate|rate|rates|per gram|market price|gold price)\b|سعر الذهب|للغرام|للجرام|الغرام")
_QUESTION = re.compile(r"[?؟]|^(?:what|how|why|when|is|are|does|do|can|could|will|would)\b|^(?:هل|كم|ما|متي|كيف|ليش|وش|ايش)\b")


# hand-overs that the customer's own Accept settles: they chose the quote they have
SETTLED_BY_ACCEPTING = ("customer_wants_change_after_quote", "customer_asked_for_jeweller", "customer_prefers_stock_piece")


def applies(ctx: ToolContext, state: CaseState) -> bool:
    """A quote is with the customer and undecided (including while a revision of it is being prepared)."""
    if state.approval_followup_pending:
        return False
    if state.revises_quote_id:
        if any(not field.startswith("tweak_") for field in state.pending_fields):
            return False  # the revision still needs a detail: the ordinary conversation reads the answer
        earlier = ctx.session.get(QuoteRow, state.revises_quote_id)
        return earlier is not None and earlier.status in ("sent", "superseded")
    if not state.sent or not state.quote_id:
        return False
    row = ctx.session.get(QuoteRow, state.quote_id)
    return row is not None and row.status == "sent"


def _stone_label(spec: Spec, lang: str) -> str:
    from app.tools.impl import _STONE_NAMES
    centre = spec.centre_stone()
    kind = centre.type if centre else ""
    return _STONE_NAMES[lang].get(kind, "stone" if lang == "en" else "حجر")


def proposed_change(spec: Spec, text: str, interpreted: Spec | None) -> tuple[Spec, list[str]]:
    """The design the customer is now asking for, and which details differ. Explicit words come first; the model's reading adds
    what the rules cannot see (it is only trusted for details the customer's words state)."""
    changed_spec, changed = apply_corrections(spec, text)
    changed = [c for c in changed if c != "budget_aed"]
    if changed_spec is not None and "budget_aed" not in changed:
        changed_spec.budget_aed = spec.budget_aed.model_copy(deep=True)  # a budget alone is not a change of design
    result = changed_spec or spec.model_copy(deep=True)
    prepared = rules.prepare(text)
    if _NO_STONE.search(prepared) and result.stones.value:
        result.stones.value, result.stones.source, result.stones.confidence = [], Source.CUSTOMER_MODIFICATION, 1.0
        changed.append("stones_removed")
    if interpreted is not None:
        for name in _DESIGN_FIELDS:
            new, old = getattr(interpreted, name), getattr(result, name)
            if (new.present and new.value != old.value and new.source in (Source.TEXT, Source.CUSTOMER_ANSWER)
                    and new.confidence >= 0.9 and name not in changed):
                old.value, old.confidence, old.source, old.hedged = new.value, CONF_ANSWER, Source.CUSTOMER_MODIFICATION, False
                changed.append(name)
    centre = result.centre_stone()
    if centre is not None and "centre_stone" not in changed and re.search(r"\binstead\b|\brather than\b|\bswitch\b|بدل", prepared):
        # "a ruby instead of the diamond": two stones are named, and the one that is not in the quote is the one wanted
        wanted = [kind for kind in rules.stone_types_in_text(prepared) if kind != centre.type]
        if len(wanted) == 1:
            centre.type = wanted[0]
            centre.set_field("type", CONF_ANSWER, Source.CUSTOMER_MODIFICATION.value, False)
            result.stone_type_candidates = []
            changed.append("centre_stone")
    if "karat" in changed:
        result.karat_options, result.karat_candidates = [], []
    if changed:
        result.version = spec.version + 1
    return result, list(dict.fromkeys(changed))


def _say(ctx: ToolContext, state: CaseState, template: str, kind: str = "status", **slots) -> None:
    from .loop import post_fixed
    post_fixed(ctx, state, template, kind=kind, **slots)


def start_revision(ctx: ToolContext, state: CaseState, spec: Spec, changed: list[str], text: str) -> None:
    """Set the case up so the usual loop prices the new design and puts it in front of the jeweller."""
    from .loop import audit
    current = ctx.session.get(QuoteRow, state.quote_id) if state.quote_id else None
    if not state.revises_quote_id:
        state.revises_quote_id = state.quote_id
    elif current is not None and current.status in ("draft", "pending_approval"):
        current.status = "superseded"  # a second change before the first revision was decided replaces it
    earlier = ctx.session.get(QuoteRow, state.revises_quote_id)
    if earlier is not None and (earlier.request_json or {}).get("sku"):
        spec.based_on_sku = spec.based_on_sku or earlier.request_json["sku"]
        piece = next((o for o in state.stock_options if o["sku"] == spec.based_on_sku), None)
        spec.based_on_name = spec.based_on_name or (piece or {}).get("name_en") or spec.based_on_sku
    state.spec = spec.refresh(ctx.settings.ask_below_confidence, ctx.settings.flag_below_confidence)
    state.reset_for_new_quote()
    state.quote_id = state.quote_status = state.price_failure = state.escalation = None
    state.rate_checked = state.price_notice_sent = False
    state.match_done, state.stock_step, state.stock_choice, state.defer_to_stock = True, "done", "custom", False
    stock_choice.force_custom(state)
    state.details_confirmed, state.confirm_attempts = True, 0
    state.pending_fields, state.confirming, state.tweak_options = [], [], []
    state.ask_attempts = {field: 0 for field in state.ask_attempts}
    state.ask_attempts["budget_aed"] = 1  # no new questions about money: they are looking at a figure already
    state.unclear_streak = 0
    audit(ctx, state, "revise_quote", "policy", "customer asked for a change after the quote: " + ", ".join(changed),
          {"customer_message": text}, {"revises": state.revises_quote_id, "changed": changed}, None, 0)
    _say(ctx, state, "after_quote_revising", quote=state.revises_quote_id)


def withdraw_revision(ctx: ToolContext, state: CaseState) -> None:
    """The customer took the earlier quote, or the revision was refused: the earlier one is the case's quote again."""
    if not state.revises_quote_id:
        return
    for row in ctx.session.query(QuoteRow).filter(QuoteRow.case_id == state.case_id,
                                                  QuoteRow.status.in_(["draft", "pending_approval"])):
        row.status = "superseded"
    earlier = ctx.session.get(QuoteRow, state.revises_quote_id)
    state.quote_id, state.quote_status = state.revises_quote_id, earlier.status if earlier else None
    if earlier is not None and earlier.spec_json:
        state.spec = Spec.model_validate(earlier.spec_json)
    state.revises_quote_id, state.price_failure, state.escalation = None, None, None
    state.sent, state.approval_requested, state.preview_done, state.watching = True, True, True, True
    state.pending_fields, state.confirming, state.tweak_options = [], [], []


def replace_earlier(ctx: ToolContext, state: CaseState) -> None:
    """The revised quote has just been sent: it takes the earlier one's place."""
    earlier = ctx.session.get(QuoteRow, state.revises_quote_id) if state.revises_quote_id else None
    if earlier is not None and earlier.status == "sent":
        earlier.status = "superseded"
        for watch in ctx.session.query(RateWatch).filter_by(quote_id=earlier.id, status="active"):
            watch.status = "cancelled"
        for reminder in ctx.session.query(Reminder).filter(Reminder.quote_id == earlier.id,
                                                           Reminder.status.in_(["pending", "due"])):
            reminder.status = "cancelled"
    state.revises_quote_id = None


def _ask_stone_size(ctx: ToolContext, state: CaseState, smaller: bool) -> None:
    centre = state.spec.centre_stone()
    current = centre.carat_each
    options = [c for c in (Decimal("0.25"), Decimal("0.5"), Decimal("0.75"), Decimal("1"), Decimal("1.5"), Decimal("2"))
               if (c < current if smaller else c > current)]
    options = options[-3:] if smaller else options[:3]
    if not options:
        _say(ctx, state, "after_quote_any_size", kind="question", carat=format_number(current, state.language),
             stone=_stone_label(state.spec, state.language))
    else:
        joiner = "، " if state.language == "ar" else ", "
        _say(ctx, state, "after_quote_which_size", kind="question", carat=format_number(current, state.language),
             stone=_stone_label(state.spec, state.language),
             options=joiner.join(format_number(c, state.language) for c in options))
    state.pending_fields = ["tweak_carat"]
    state.tweak_options = [str(c) for c in options]


def handle(ctx: ToolContext, case: Case, state: CaseState, text: str, *, image_path: str | None = None) -> CaseState:
    from .loop import (_answer_karat_rates, _confirmed_summary, _handle_stock_browse_request, _karat_rate_request, advance,
                       audit, run_tool, save_state)

    def done(waiting: str | None = "customer") -> CaseState:
        state.waiting = waiting
        save_state(ctx, case, state)
        return state

    if image_path:
        case.photos_json = [*(case.photos_json or []), {
            "path": image_path, "expires_at": (ctx.now() + timedelta(days=ctx.settings.retention_days)).isoformat()}]
        if state.spec is not None and image_path not in state.spec.reference_images:
            state.spec.reference_images.append(image_path)
        state.image_path = state.image_path or image_path
    prepared = rules.prepare(text)
    asked_size = "tweak_carat" in state.pending_fields
    state.pending_fields, state.confirming, state.tweak_options = [], [], []

    if state.bundle_id:  # two options are on the table: a change to either is the jeweller's to arrange
        if _WANTS_CHANGE.search(prepared) or _SMALLER.search(prepared) or _BIGGER.search(prepared) or rules.extract_karats(prepared):
            state.escalation = "customer_wants_change_after_quote"
            _say(ctx, state, "after_quote_handover", kind="help")
            state.finished, state.outcome = False, None
            save_state(ctx, case, state)
            return advance(ctx, state.case_id)

    if guard.classify(text) == "human":
        state.escalation = "customer_asked_for_jeweller"
        _say(ctx, state, "help_human", kind="help")
        state.finished, state.outcome = False, None
        save_state(ctx, case, state)
        return advance(ctx, state.case_id)

    if stock_choice.is_collection_browse_request(text):
        return _handle_stock_browse_request(ctx, case, state, text)

    karats = _karat_rate_request(text, awaiting_karat=False)
    if karats is None and _RATE.search(prepared):
        karats = rules.extract_karats(prepared) or list(KARATS)
    if karats is not None and _RATE.search(prepared):
        _answer_karat_rates(ctx, state, karats)
        return done(state.waiting or "customer")

    interpreted = run_tool(ctx, state, "extract_spec",
                           {"text": text, "language": state.language, "existing_spec": state.spec, "image_path": image_path},
                           "policy", "read a message sent after the quote") if text.strip() or image_path else None
    if interpreted is not None:
        state.escalation = None
    read = interpreted.spec if interpreted is not None else None
    centre = state.spec.centre_stone() if state.spec else None

    answer = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(?:carats?|ct|قيراط)?\s*", prepared)
    if asked_size and answer and centre is not None:
        text, prepared = f"{answer.group(1)} carat", f"{answer.group(1)} carat"

    spec, changed = proposed_change(state.spec, text, read)
    if changed:
        start_revision(ctx, state, spec, changed, text)
        save_state(ctx, case, state)
        return advance(ctx, state.case_id)

    budget = rules.extract_budget(prepared)
    if budget is not None:
        state.spec.budget_aed.value, state.spec.budget_aed.confidence = budget, CONF_ANSWER
        state.spec.budget_aed.source, state.spec.budget_aed.hedged = Source.CUSTOMER_MODIFICATION, False

    if (_SMALLER.search(prepared) or _BIGGER.search(prepared)) and _STONE_WORD.search(prepared):
        if centre is None or centre.carat_each is None:
            _say(ctx, state, "after_quote_no_stone", kind="question")
        else:
            _ask_stone_size(ctx, state, bool(_SMALLER.search(prepared)))
        return done()
    if image_path:
        state.escalation = "customer_wants_change_after_quote"
        _say(ctx, state, "after_quote_photo", kind="help")
        state.finished, state.outcome = False, None
        save_state(ctx, case, state)
        return advance(ctx, state.case_id)
    if _CHEAPER.search(prepared) or budget is not None:
        _say(ctx, state, "after_quote_what_cheaper", kind="question")
        return done()
    if _VAT.search(prepared):
        _say(ctx, state, "after_quote_vat")
        return done()
    if _PROCESS.search(prepared):
        _say(ctx, state, "after_quote_process")
        return done()
    if _DETAILS.search(prepared):
        summary = _confirmed_summary(ctx, state)
        _say(ctx, state, "details_answer" if summary else "after_quote_open", **({"summary": summary} if summary else {}))
        return done()
    if _DECLINES.search(prepared):
        _say(ctx, state, "after_quote_declined")
        return done()
    if _ACCEPTS.search(prepared) or confirm.read_reply(text) in ("yes", "fixed", "flexible"):
        _say(ctx, state, "after_quote_accept_hint")
        return done()
    if _WANTS_CHANGE.search(prepared):
        _say(ctx, state, "after_quote_what_change", kind="question")
        return done()
    if guard.classify(text) == "unsupported":
        _say(ctx, state, "help_unsupported", kind="help")
        return done()
    if guard.is_smalltalk(text):
        _say(ctx, state, "after_quote_open")
        return done()
    audit(ctx, state, "after_quote_unclear", "policy", "could not read a question or a change", {"customer_message": text}, None, None, 0)
    _say(ctx, state, "after_quote_unknown" if _QUESTION.search(prepared) else "after_quote_open", kind="help")
    return done()
