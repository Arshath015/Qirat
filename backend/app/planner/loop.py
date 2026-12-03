"""The planner loop.

    state -> legal moves (code) -> choice (LLM among legal moves, else default order) -> args (code)
          -> tool -> apply result to state -> audit row -> repeat, until it must wait or is done.

The LLM never writes a number and never builds tool arguments. It sees a state summary with no amounts,
returns only a tool name, and anything illegal or malformed falls back to the default order. Customer
text comes from templates (numbers injected by code) and passes the number check before it is sent.
"""
from __future__ import annotations

import json
import re
import secrets
import time
from difflib import SequenceMatcher
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
from pathlib import Path

from pydantic import BaseModel

from app.db.models import AuditLog, Case, Inbox, NumberCheckLog, Outbox, QuoteRow
from app.approval.followup import FollowupError, classify_customer_reply, draft_customer_message
from app.llm.base import LLMProvider, LLMProviderError
from app.messages import templates as T
from app.messages import greetings
from app.messages.history import recent_conversation
from app.numcheck.format import format_number
from app.spec import hedge, rules, sizing
from app.spec.extract import (
    RawMultipleValues, apply_corrections, classify_stock_browse_intent, classify_stock_custom_choice,
)
from app.spec.schema import CONF_ANSWER, CONF_STATED, HEDGE_CAP, KARATS, Attr, Source, Spec, StoneSpec
from app.tools.core import REGISTRY, ToolContext, next_id

from . import after_quote, confirm, guard, policy, reply, stock_choice
from .policy import FINISH, WAIT_CUSTOMER, WAIT_JEWELLER
from .state import CaseState, MultiPieceOrder

PLANNER_SYSTEM = (
    "You plan the next step of a jewellery custom-order agent. You are given the case state and a list of "
    "legal next moves. Choose exactly one of the legal moves. Reply with ONLY JSON: "
    '{"tool": "<one of legal_next_moves>", "reason": "<short reason, no numbers>"}. '
    "Never include prices, weights or any other numbers."
)

_ARABIC = re.compile(r"[؀-ۿ]")
_STOCK_CUSTOM_CHOICE_TEXT = re.compile(
    r"\b(?:custom|bespoke|tailor(?:ed)?|made to (?:my|the|your) exact)\b"
    r".{0,100}\b(?:stock|ready[- ]made|in[- ]stock)\b"
    r"|\b(?:stock|ready[- ]made|in[- ]stock)\b"
    r".{0,100}\b(?:custom|bespoke|tailor(?:ed)?|made to (?:my|the|your) exact)\b"
    r"|(?:مخصص|تفصيل|حسب الطلب).{0,100}(?:مخزون|جاهز|متوفر)"
    r"|(?:مخزون|جاهز|متوفر).{0,100}(?:مخصص|تفصيل|حسب الطلب)",
    re.I,
)
COUNT_CONTEXT_THRESHOLD = 0.8
_UNDECIDED = re.compile(r"\b(?:not (?:really |so )?sure|unsure|don'?t know|do not know|no idea|idk|dunno|still (?:don'?t know|deciding|thinking)|"
                        r"can'?t decide)\b|ما ادري|مدري|مو متاكد|مب متاكد|مش متاكد|ما اعرف|محتار")


def _explicit_stock_custom_choice_request(text: str) -> bool:
    prepared = rules.prepare(text)
    if not _STOCK_CUSTOM_CHOICE_TEXT.search(prepared):
        return False
    return bool(re.search(
        r"\b(?:compare|open to|or|both|either|also|options?)\b|أو|او|كلاهما|الاثنين|معا|منفتح",
        prepared,
    ))


def _is_pause_request(text: str) -> bool:
    normalized = rules.prepare(text).strip(" .!,؟?")
    return normalized == "wait" or bool(re.search(
        r"\b(?:give me a moment|take my time|think about it|come back later|need some time|not ready yet)\b",
        normalized,
    ))


def _is_browse_recovery_turn(text: str) -> bool:
    normalized = rules.prepare(text)
    return bool(re.search(
        r"\b(?:why do you keep asking|are you even reading|not reading what|asked me the same|"
        r"keep repeating|same question again)\b",
        normalized,
    )) or bool(re.fullmatch(r"[.…\s]{1,6}", text or ""))


def _has_recent_browse_request(history: list[dict[str, str]]) -> bool:
    return any(
        message.get("speaker") == "customer"
        and stock_choice.is_collection_browse_request(message.get("text", ""))
        for message in history[-8:]
    )


def _is_context_recap_request(text: str) -> bool:
    return bool(re.search(
        r"\b(?:where were we|what were we at|what were we discussing|remind me where we left off)\b",
        rules.prepare(text),
    ))


def _is_ordering_process_question(text: str) -> bool:
    return bool(re.search(
        r"\b(?:ordering process|how .* order(?:ing)? works?|how .* process works?)\b",
        rules.prepare(text),
    ))


def _is_recorded_value_challenge(text: str) -> bool:
    return bool(re.search(
        r"\b(?:i don'?t think i said|i never said|did i say|are you sure|that'?s not what i said)\b",
        rules.prepare(text),
    ))


def _is_ring_size_fit_question(text: str) -> bool:
    normalized = rules.prepare(text)
    return bool(re.search(r"\bring size\b", normalized) and re.search(
        r"\b(?:ok|okay|too big|too small|fit|fits|comfortable)\b", normalized,
    ))


def _is_other_colour_question(text: str) -> bool:
    normalized = rules.prepare(text)
    return bool(re.search(
        r"\b(?:anything|any colour|any color)\b.{0,30}\b(?:other than|besides|except)\b|"
        r"\bother than (?:those|these) (?:three|options)\b",
        normalized,
    ))


def _is_second_piece_request(text: str) -> bool:
    return bool(re.search(
        r"\b(?:second|another|additional)\s+ring\b|\bring for my partner\b|"
        r"\badd (?:a )?(?:second|another) ring\b",
        rules.prepare(text),
    ))


def _is_explicit_custom_made_request(text: str) -> bool:
    normalized = rules.prepare(text)
    return bool(
        re.search(
            r"\b(?:made to (?:my|the|your) exact|custom(?:ised|ized)?|bespoke|made to order|"
            r"to be made|to make|make (?:me |us )?a|need (?:a|an|to make) .* (?:ring|necklace|bracelet|earrings|pendant|bangle))\b",
            normalized,
        )
        or re.search(r"(?:حسب الطلب|تفصيل|مخصص|يصنع|تصنيع)", normalized)
    )


def _has_minimal_stock_spec(state: CaseState) -> bool:
    if state.spec is None:
        return False
    return bool(
        state.spec.karat.present
        or state.spec.colour.present
        or state.spec.size.present
        or state.spec.budget_aed.present
        or (state.spec.centre_stone() is not None
            and state.spec.centre_stone().type not in ("", "unknown"))
    )


def _stock_browse_mismatches(state: CaseState) -> list[str]:
    if state.spec is None:
        return []
    preferences = [
        ("karat", state.spec.karat.present, state.spec.karat.value),
        ("colour", state.spec.colour.present, state.spec.colour.value),
    ]
    active = [(name, value) for name, present, value in preferences if present and value is not None]
    if active:
        for option in state.stock_options:
            if all(
                (name != "karat" or option.get("karat") == value)
                and (name != "colour" or option.get("colour") == value)
                for name, value in active
            ):
                return []
    mismatches: list[str] = []
    for option in state.stock_options:
        if state.spec.karat.present and option.get("karat") is not None:
            if int(option["karat"]) != state.spec.karat.value:
                mismatches.append("karat")
        if state.spec.colour.present and option.get("colour"):
            if option["colour"] != state.spec.colour.value:
                mismatches.append("colour")
    return list(dict.fromkeys(mismatches))


def _is_platinum_availability_question(text: str) -> bool:
    normalized = rules.prepare(text)
    return "platinum" in normalized and bool(re.search(
        r"\b(?:do you|can you|available|availability|make|do)\b|\bplatinum\b.{0,20}\?",
        normalized,
    ))


def detect_language(text: str, default: str = "en") -> str:
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return default
    return "ar" if sum(1 for c in letters if _ARABIC.match(c)) / len(letters) > 0.4 else "en"


def _recover_recent_rate_answer(history: list[dict[str, str]]) -> list[int]:
    """Recover rate-answer context for cases created before the context marker was persisted."""
    for message in reversed(history):
        body = message.get("text", "")
        if (message.get("speaker") == "assistant" and message.get("kind") == "status"
                and re.search(r"\bper\s+gram\b|للغرام|للجرام", body)):
            return rules.extract_karats(body)
    return []


# ------------------------------------------------------------------ persistence helpers
def load_state(ctx: ToolContext, case_id: str) -> tuple[Case, CaseState]:
    case = ctx.session.get(Case, case_id)
    if case is None:
        raise KeyError(f"Unknown case {case_id}")
    state = CaseState.model_validate(case.state_json)
    if state.last_question_outbox_id is None:
        rows = (ctx.session.query(Outbox)
                .filter_by(case_id=case_id, kind="question")
                .order_by(Outbox.id.desc())
                .limit(3).all())
        state.recent_questions = [row.body for row in reversed(rows)]
        latest = (ctx.session.query(Outbox.id)
                  .filter_by(case_id=case_id)
                  .order_by(Outbox.id.desc()).first())
        state.last_question_outbox_id = latest[0] if latest else 0
    return case, state


def save_state(ctx: ToolContext, case: Case, state: CaseState) -> None:
    ctx.session.flush()
    cursor = state.last_question_outbox_id or 0
    new_messages = (ctx.session.query(Outbox)
                    .filter(Outbox.case_id == state.case_id, Outbox.id > cursor)
                    .order_by(Outbox.id).all())
    for message in new_messages:
        state.last_question_outbox_id = message.id
        if message.kind != "question":
            continue
        has_specialized_followup = bool(
            state.confirming
            or state.chosen_sku
            or state.pick_to_confirm
            or (state.spec and state.spec.based_on_sku)
            or (state.spec and any(
                field in ("karat", "colour", "size", "stone_carat")
                and getattr(state.spec, field).hedged
                for field in state.pending_fields
                if hasattr(state.spec, field)
            ))
            or state.stock_step in ("show", "pick_answer")
        )
        offered_choice = bool(state.spec and (state.spec.karat_candidates or state.spec.size_candidates
                                              or state.spec.carat_candidates))  # "either 22 or 24" is still open
        if ((state.confirming or offered_choice) and _turn_moved(ctx, state, message.id)
                and any(_questions_near_duplicate(message.body, earlier) for earlier in state.recent_questions[-3:])):
            intro = "متى كنت جاهزاً:" if state.language == "ar" else "Whenever you're ready:"
            message.body = T.render("question_loop_alternate", state.language if state.language in T.TEMPLATES else "en",
                                    intro=intro, question=message.body)
        if (not has_specialized_followup
                and (state.stock_step != "answer" or message.body in state.recent_questions[-3:]
                     or f"{message.body}" in (greetings.strip_greeting(q) for q in state.recent_questions[-3:]))
                and any(_questions_near_duplicate(message.body, earlier) for earlier in state.recent_questions[-3:])):
            repeated_body = message.body
            language = state.language if state.language in T.TEMPLATES else "en"
            moved = _turn_moved(ctx, state, message.id)
            alternate = _alternate_pending_question(state, language, moved)
            if alternate is None and moved:
                pass  # they asked or told us something: asking the open question again is right, not a loop
            elif alternate and (moved or not any(
                _questions_near_duplicate(alternate, earlier) for earlier in state.recent_questions[-3:]
            )):
                message.body = alternate
                audit(
                    ctx, state, "question_loop_guard", "policy",
                    "rephrased a near-duplicate question to avoid repeating the same prompt",
                    {"repeated_question": repeated_body},
                    {"alternative_question": alternate}, None, 0,
                )
            else:
                message.body = T.render("question_loop_guard", language)
                message.kind = "help"
                state.escalation = "customer_repeated_question_loop_guard"
                state.pending_fields, state.confirming = [], []
                state.waiting = "jeweller"
                audit(
                    ctx, state, "question_loop_guard", "policy",
                    "replaced a repeated question with a jeweller handoff",
                    {"repeated_question": repeated_body},
                    {"escalation": state.escalation}, None, 0,
                )
        state.recent_questions = [*state.recent_questions, message.body][-3:]
    case.state_json = state.model_dump(mode="json")
    case.spec_json = state.spec.model_dump(mode="json") if state.spec else None
    case.language = state.language
    case.updated_at = ctx.now()
    case.status = ("done" if state.finished and state.outcome == "completed" else
                   "rejected" if state.outcome == "rejected" else
                   "needs_attention" if (state.escalation or state.price_failure) else
                   "waiting_customer" if state.waiting == "customer" else
                   "waiting_jeweller" if state.waiting == "jeweller" else "open")
    ctx.session.flush()


def _questions_near_duplicate(first: str, second: str) -> bool:
    def normalized(text: str) -> str:
        return " ".join(re.findall(r"\w+", text.casefold()))

    first_numbers = re.findall(r"\d+(?:\.\d+)?", first)
    second_numbers = re.findall(r"\d+(?:\.\d+)?", second)
    if first_numbers != second_numbers:
        return False
    left, right = normalized(first), normalized(second)
    return bool(left and right and SequenceMatcher(None, left, right).ratio() >= 0.88)


def _turn_marker(state: CaseState) -> str:
    """Where the request stands: the details recorded, and how far the stock-or-custom choice has got."""
    return f"{_fingerprint(state.spec)}|{state.stock_choice}|{state.details_confirmed}"


def _turn_moved(ctx: ToolContext, state: CaseState, question_id: int) -> bool:
    """True when this customer turn changed the request or was answered with something besides the question."""
    if _turn_marker(state) != state.turn_start_spec:
        return True
    if state.help_chips:  # "sorry, I didn't catch that": nothing moved
        return False
    return (ctx.session.query(Outbox.id)
            .filter(Outbox.case_id == state.case_id, Outbox.id > state.turn_start_outbox_id, Outbox.id != question_id,
                    Outbox.kind != "question").first()) is not None


def _alternate_pending_question(state: CaseState, language: str, moved: bool = False) -> str | None:
    labels = {
        "piece_type": ("what kind of jewellery piece are you looking for?", "ما نوع قطعة المجوهرات التي تبحث عنها؟"),
        "karat": ("which gold purity should I use for your piece?", "ما عيار الذهب الذي تفضله لقطعتك؟"),
        "size": (
            f"what {_piece_label(state)} size should I use for your piece?",
            f"ما مقاس {_piece_label(state)} الذي أستخدمه لقطعتك؟",
        ),
        "colour": ("would you prefer yellow, white or rose gold?", "هل تفضل الذهب الأصفر أم الأبيض أم الوردي؟"),
        "stone_type": ("which centre stone would you like, or are you still deciding?",
                       "ما الحجر المركزي الذي تفضله، أم أنك ما زلت تقرر؟"),
        "stone_carat": ("what centre-stone size would you like, or would you like help choosing?",
                        "ما حجم الحجر المركزي الذي تفضله، أم تريد مساعدة في الاختيار؟"),
        "side_stone_type": ("which side stones would you like?", "ما نوع الأحجار الجانبية التي تفضلها؟"),
        "side_stone_carat": ("what size should the side stones be?", "ما حجم الأحجار الجانبية؟"),
        "budget_aed": ("would you like to share an optional budget, or skip it?",
                       "هل تود مشاركة ميزانية اختيارية أم تفضل تخطي ذلك؟"),
        "budget_range": ("which of the budget amounts should I use as your maximum?",
                         "أي مبلغ من مبالغ الميزانية أستخدمه كحد أقصى؟"),
        "confirm": ("please tell me what to change, or confirm these details are correct.",
                    "أخبرني ما الذي تريد تغييره أو أكد أن هذه التفاصيل صحيحة."),
        "confirm_change": ("which detail would you like me to change?", "ما التفصيل الذي ترغب في تغييره؟"),
        "stock_choice": ("would you like to choose a ready-made piece, have one made to your details, or consider both?",
                         "هل تفضل قطعة جاهزة أم تصميم قطعة حسب التفاصيل أم كليهما؟"),
        "stock_pick": ("which of the pieces shown would you like? You can name one or say none of them.",
                       "أي قطعة من المعروض تفضل؟ يمكنك وصفها أو القول إن أياً منها لا يناسبك."),
        "pick_confirm": ("should I send this selected piece to the jeweller as shown, or would you like changes first?",
                         "هل أرسل هذه القطعة المختارة إلى الصائغ كما هي أم ترغب في تعديلها أولاً؟"),
        "stock_more_confirmation": ("would you like to see more pieces or continue with one of these?",
                                   "هل ترغب في رؤية قطع أخرى أم المتابعة بإحدى هذه القطع؟"),
    }
    if moved:
        alternatives = [("Whenever you're ready:", "متى كنت جاهزاً:"), ("To carry on:", "لنكمل:"),
                        ("Next, then:", "التالي إذن:")]
    else:
        alternatives = [("Let me ask that more directly:", "دعني أطرح السؤال بطريقة أوضح:")]
        if state.unclear_streak >= 2:
            alternatives.append(("I may have phrased that poorly.", "ربما لم أصغ السؤال بوضوح."))
    for field in reversed(state.pending_fields):
        if field not in labels:
            continue
        phrase = labels[field][1 if language == "ar" else 0]
        if not moved and any(
                phrase in earlier and earlier.startswith(("Whenever", "To carry on", "Next, then", "متى كنت", "لنكمل", "التالي"))
                for earlier in state.recent_questions[-3:]):
            continue  # already rephrased once and nothing moved since: time for a person
        for wrapper in alternatives:
            body = T.render(
                "question_loop_alternate", language,
                intro=wrapper[1 if language == "ar" else 0], question=phrase,
            )
            if (body not in state.recent_questions[-1:] if moved else
                    not any(_questions_near_duplicate(body, earlier) for earlier in state.recent_questions[-3:])):
                return body
    return None


def audit(ctx: ToolContext, state: CaseState, tool: str, decided_by: str, reason: str | None, inp, out,
          confidence: float | None, latency_ms: float, error: str | None = None) -> None:
    state.steps += 1
    ctx.session.add(AuditLog(case_id=state.case_id, step_no=state.steps, ts=ctx.now(), tool=tool,
                             decided_by=decided_by, reason=reason, input_json=inp, output_json=out,
                             confidence=confidence, latency_ms=round(latency_ms, 1), error=error))
    ctx.session.flush()


def post(ctx: ToolContext, state: CaseState, template: str, kind: str = "status", **slots) -> None:
    """A short status message (e.g. 'awaiting approval'): wording by the LLM when available, else the template."""
    from app.messages.speak import speak
    # (the status messages never respond to the customer's last words: the wording model once promised to 'see if we can adjust the
    # price' to a customer who had only asked for a cheaper piece)
    composed = speak(ctx, template, state.language, customer_said=None, **slots)
    ctx.session.add(Outbox(case_id=state.case_id, channel="chat", kind=kind, language=state.language,
                           body=composed.text, sent_at=ctx.now()))


def post_fixed(ctx: ToolContext, state: CaseState, template: str, kind: str = "help", **slots) -> str:
    """A message about what the assistant can NOT do, sent word for word from the template: never through the wording model, which once
    answered 'do you deliver to Abu Dhabi?' with 'We do deliver to Abu Dhabi' (a promise nobody made)."""
    lang = state.language if state.language in T.TEMPLATES else "en"
    if template in ("question_unknown", "clarify_question") and state.price_failure and not state.pending_fields:
        template, kind, slots = "price_pending_again", "status", {}
    body = T.render(template, lang, **slots)
    ctx.session.add(Outbox(case_id=state.case_id, channel="chat", kind=kind, language=state.language, body=body,
                           sent_at=ctx.now()))
    return body


def acknowledge_photo(ctx: ToolContext, state: CaseState) -> None:
    """Tell the customer what was read from their photo, so they can correct it."""
    ph = state.spec.photo if state.spec else None
    if ph and ph.available and ph.metal_colour and state.spec.colour.source and state.spec.colour.source.value == "photo":
        state.photo_note_colour = T.COLOURS[state.language].get(ph.metal_colour, ph.metal_colour)


# ------------------------------------------------------------------ tool execution
def run_tool(ctx: ToolContext, state: CaseState, name: str, args: dict, decided_by: str, reason: str | None):
    """Validate, run, audit. Returns the output model, or None when the tool raised (state is escalated)."""
    t = REGISTRY[name]
    inp = t.input_model.model_validate(args)
    inp_json = inp.model_dump(mode="json")
    start = time.perf_counter()
    try:
        out = t.fn(ctx, inp)
    except Exception as e:  # a tool failure escalates to a human; it must not crash the case
        audit(ctx, state, name, decided_by, reason, inp_json, None, None, (time.perf_counter() - start) * 1000,
              error=f"{e.__class__.__name__}: {e}"[:500])
        state.escalation = f"tool_error:{name}"
        return None
    out_json = out.model_dump(mode="json")
    audit(ctx, state, name, decided_by, reason, inp_json, out_json, getattr(out, "confidence", None),
          (time.perf_counter() - start) * 1000)
    return out


def apply_result(ctx: ToolContext, state: CaseState, name: str, out: BaseModel) -> None:
    if name in stock_choice.STOCK_TOOLS:
        stock_choice.apply(state, name, out)
        return
    if name == "extract_spec":
        previous_carat_range = state.spec.carat_range if state.spec is not None else []
        state.spec = out.spec
        state.spec.language = state.language  # the spec carries the case's language, never a stale default
        if state.spec.carat_range and state.spec.carat_range != previous_carat_range:
            low, high = state.spec.carat_range
            post_fixed(
                ctx, state, "stone_carat_range_noted", kind="status",
                carat_low=T.format_number(low, state.language),
                carat_high=T.format_number(high, state.language),
            )
    elif name == "ask_customer":
        for q in out.questions:
            state.ask_attempts[q.field] = state.ask_attempts.get(q.field, 0) + 1
        state.pending_fields = [q.field for q in out.questions]
        state.confirming = list(out.confirming)
        if out.questions:
            state.photo_note_colour = None  # it was said as part of this question
        state.suggestion = out.suggestion.model_dump(mode="json") if out.suggestion else None
    elif name == "confirm_details":
        state.pending_fields, state.confirm_attempts = ["confirm"], state.confirm_attempts + 1
    elif name == "get_gold_rate":
        state.rate_checked = True
        wanted = state.spec.karat.value if state.spec and state.spec.karat.present else None
        ok = [r for r in out.rates if (wanted is None or r.karat == wanted) and not r.stale]
        if not ok:
            state.price_failure = "No current gold rate for this karat; the jeweller must enter today's rate."
    elif name == "match_inventory":
        state.match_done = True
        state.top_sku = out.candidates[0].sku if out.candidates else None
        state.top_reliable = out.match.reliable_match_found
        stock_choice.on_match(ctx, state, out)
    elif name == "price_quote":
        if out.status == "ok":
            state.quote_id, state.quote_status, state.price_failure = out.quote_id, "draft", None
            state.preview_done = state.approval_requested = False
        else:
            state.price_failure = out.error or "Could not price this request."
    elif name == "render_preview":
        state.preview_done = True  # whatever the status: a preview never blocks the quote
    elif name == "request_approval":
        if state.photo_note_colour:  # nothing was left to ask, so say what we read from the photo now
            post(ctx, state, "photo_read", colour=state.photo_note_colour)
            state.photo_note_colour = None
        state.approval_requested, state.quote_status = True, "pending_approval"
        post(ctx, state, "awaiting_approval")
    elif name == "send_quote":
        if out.status == "sent":
            after_quote.replace_earlier(ctx, state)  # a revised quote takes the earlier one's place only once it is with them
            state.sent, state.quote_status, state.previous_quote_id = True, "sent", None
        elif out.status == "blocked":
            state.escalation = "number_check_blocked"
    elif name == "create_job_ticket":
        state.ticketed = True
    elif name == "watch_rate":
        state.watching = True


def refresh_quote_status(ctx: ToolContext, state: CaseState) -> None:
    if state.quote_id:
        row = ctx.session.get(QuoteRow, state.quote_id)
        if row is not None:
            state.quote_status = row.status
            state.sent = state.sent or row.status == "sent"


# ------------------------------------------------------------------ choosing
def choose(ctx: ToolContext, state: CaseState, legal: list[str]) -> tuple[str, str, str | None]:
    default = legal[0]
    if len(legal) == 1 or not ctx.settings.planner_use_llm or ctx.llm is None:
        return default, "policy", None
    summary = policy.state_summary(state, legal, ctx.settings.ask_below_confidence)
    try:
        raw = ctx.llm.generate_json(PLANNER_SYSTEM, json.dumps(summary))
        data = json.loads(raw)
        tool, reason = data["tool"], str(data.get("reason", ""))[:200]
    except (LLMProviderError, json.JSONDecodeError, KeyError, TypeError) as e:
        return default, "fallback", f"planner LLM unusable ({e.__class__.__name__})"
    if tool not in legal:
        return default, "fallback", f"planner LLM chose illegal move {tool!r}; legal were {legal}"
    return tool, "llm", reason


# ------------------------------------------------------------------ the loop
def advance(ctx: ToolContext, case_id: str) -> CaseState:
    """Run until the case must wait for a person, is finished, or hits the step limit."""
    case, state = load_state(ctx, case_id)
    state.waiting = None
    ask_below = ctx.settings.ask_below_confidence
    started_at = state.steps
    while not state.finished and state.steps - started_at < ctx.settings.planner_max_steps:
        stock_choice.refresh_bundle(ctx, state)
        refresh_quote_status(ctx, state)
        if state.revises_quote_id and state.quote_status == "rejected":
            earlier = state.revises_quote_id
            after_quote.withdraw_revision(ctx, state)
            post_fixed(ctx, state, "after_quote_rejected_revision", kind="status", quote=earlier)
        if _needs_budgeted_stone_review(state.spec, ask_below):
            state.escalation = "budgeted_stone_sizes_require_jeweller"
            budget = T.format_amount(state.spec.budget_aed.value, state.language, places=0)
            post_fixed(ctx, state, "budget_stone_size_handover", kind="status", budget=budget)
        if (state.budget_range_candidates and state.spec is not None and state.spec.budget_aed.present
                and state.stock_choice == "custom" and state.stock_step == "done"
                and not state.quote_id and not state.defer_to_stock):
            state.pending_fields, state.confirming = ["budget_range"], []
            _post_budget_range_question(ctx, state)
        if (state.budget_range_candidates and state.spec is not None and not state.spec.budget_aed.present
                and not state.pending_fields and not state.defer_to_stock
                and state.stock_step in (None, "done") and not state.chosen_sku and not state.quote_id):
            state.pending_fields, state.confirming = ["budget_range"], []
            _post_budget_range_question(ctx, state)
        if state.escalation:
            _wait(ctx, state, WAIT_JEWELLER, "policy", f"escalated: {state.escalation}")
            break
        legal = policy.legal_actions(state, ask_below, ctx.settings.stock_choice_enabled,
                                     ctx.settings.confirm_before_quote_enabled)
        if not legal:
            state.escalation = "no_legal_move"
            continue
        if legal == [WAIT_JEWELLER] and policy.exhausted_required(state, ask_below):
            state.escalation = "customer_did_not_answer:" + ",".join(policy.exhausted_required(state, ask_below))
            post_fixed(ctx, state, "help_handover")  # the customer is told what happens next, not left to think a quote exists
            continue
        choice, by, reason = choose(ctx, state, legal)
        if choice in (WAIT_CUSTOMER, WAIT_JEWELLER):
            _wait(ctx, state, choice, by, reason)
            break
        if choice == FINISH:
            if state.bundle_stage == "decided" and state.bundle_id and not state.bundle_approved:
                post_fixed(ctx, state, "bundle_rejected", kind="status")
            state.finished = True
            state.outcome = "rejected" if state.quote_status == "rejected" else "completed"
            audit(ctx, state, FINISH, by, reason, None, {"outcome": state.outcome}, None, 0)
            break
        out = run_tool(ctx, state, choice, policy.build_args(choice, state), by, reason)
        if out is None:
            continue  # escalation was set; next iteration waits for the jeweller
        browsing, said = state.defer_to_stock, reply.last_outbox_id(ctx, case_id)
        apply_result(ctx, state, choice, out)
        if (choice == "match_inventory" and browsing and not state.stock_options and not state.stock_refined
                and not reply.new_messages(ctx, case_id, said)):
            _post_no_stock_reason(ctx, state, out)
        stock_choice.after_tool(state, choice)
    else:
        if not state.finished:
            state.escalation = state.escalation or "step_limit"
            state.waiting = "jeweller"
    save_state(ctx, case, state)
    return state


def _needs_budgeted_stone_review(spec: Spec | None, ask_below: float) -> bool:
    if not spec or not spec.budget_aed.present:
        return False
    needed = spec.needs_question(ask_below)
    if "stone_carat" not in needed or "side_stone_carat" not in needed:
        return False
    return not any(field not in ("stone_carat", "side_stone_carat", "colour") for field in needed)


def _wants_jeweller_size_advice(text: str) -> bool:
    normalized = rules.prepare(text)
    return bool(
        re.search(r"\b(?:ask|talk to|speak to|consult)\b.{0,40}\bjewell?er\b|"
                  r"\bjewell?er\b.{0,40}\b(?:recommend|suggest|advise|help)\b", normalized)
        or re.search(r"الصائغ.{0,30}(?:يقترح|ينصح|يساعد)|(?:استشر|تحدث مع).{0,20}الصائغ", normalized)
    )


_WANTS_BOTH_STONES = re.compile(r"\b(?:both|both of them|the two)\b|كليهما|كلاهما|الاثنين")
_STONE_LABELS = {
    "en": {"diamond": "diamond", "ruby": "ruby", "sapphire": "sapphire", "emerald": "emerald",
           "pearl": "pearl", "moissanite": "moissanite"},
    "ar": {"diamond": "ألماس", "ruby": "ياقوت", "sapphire": "سفير", "emerald": "زمرد",
           "pearl": "لؤلؤ", "moissanite": "موزانيت"},
}


def _ask_stone_type_choice(ctx: ToolContext, state: CaseState, *, clarify_both: bool = False) -> None:
    candidates = state.spec.stone_type_candidates[:2] if state.spec else []
    labels = _STONE_LABELS.get(state.language, _STONE_LABELS["en"])
    if len(candidates) < 2:
        post_fixed(ctx, state, "ask_stone_type", kind="question")
    else:
        post_fixed(ctx, state, "ask_stone_type_both_clarify" if clarify_both else "ask_stone_type_choice",
                   kind="question", stone_a=labels.get(candidates[0], candidates[0]),
                   stone_b=labels.get(candidates[1], candidates[1]))
    state.pending_fields, state.confirming = ["stone_type"], []


def _handoff_multiple_stone_options(ctx: ToolContext, state: CaseState, text: str) -> None:
    if state.spec is None:
        raise RuntimeError("Cannot hand off multiple stone options without a spec.")
    candidates = state.spec.stone_type_candidates[:2]
    labels = _STONE_LABELS.get(state.language, _STONE_LABELS["en"])
    stone_a, stone_b = (labels.get(name, name) for name in candidates)
    note = f"Customer is considering both {stone_a} and {stone_b}; confirm placement and carat sizes before quoting."
    previous = state.spec.style_notes.value or ""
    if note not in previous:
        prefix = f"{previous}; " if previous else ""
        state.spec.style_notes.value = prefix[:max(0, 300 - len(note))] + note
        state.spec.style_notes.confidence = 1.0
        state.spec.style_notes.source = Source.CUSTOMER_MODIFICATION
        state.spec.style_notes.hedged = False
    state.spec.version += 1
    state.escalation = "customer_multiple_stones_require_jeweller"
    state.pending_fields, state.confirming = [], []
    post_fixed(ctx, state, "multiple_stone_options_handover", kind="help",
               stone_a=stone_a, stone_b=stone_b)
    audit(ctx, state, "multiple_stone_options_handover", "policy",
          "stone roles and sizes need jeweller confirmation",
          {"candidates": candidates, "customer_said": text},
          {"needs_jeweller": True, "quote_created": False}, None, 0)


def _handle_stone_type_choice(ctx: ToolContext, state: CaseState, text: str) -> bool:
    spec = state.spec
    if spec is None or not spec.stone_type_candidates:
        return False
    candidates = spec.stone_type_candidates
    mentioned = [name for name in rules.stone_types_in_text(text) if name in candidates]
    prepared = rules.prepare(text)
    contrast = re.search(r"\b(?:not|instead of|rather than)\s+([a-z]+)\b", prepared)
    if contrast and contrast.group(1) in candidates and len(candidates) == 2:
        mentioned = [name for name in candidates if name != contrast.group(1)
                     and name in rules.stone_types_in_text(text)]
    if _WANTS_BOTH_STONES.search(prepared):
        _handoff_multiple_stone_options(ctx, state, text)
        return True
    if len(mentioned) > 1:
        if spec.stone_type_both_clarify:
            _handoff_multiple_stone_options(ctx, state, text)
        else:
            spec.stone_type_both_clarify = True
            _ask_stone_type_choice(ctx, state, clarify_both=True)
        return True
    if len(mentioned) == 1:
        centre = spec.centre_stone()
        if centre is None:
            centre = StoneSpec(type=mentioned[0], role="center")
            spec.stones.value = [centre, *(spec.stones.value or [])]
        centre.type = mentioned[0]
        centre.set_field("type", 1.0, Source.CUSTOMER_ANSWER.value, False)
        spec.stones.confidence, spec.stones.source = 1.0, Source.CUSTOMER_ANSWER
        spec.stone_type_candidates, spec.stone_type_both_clarify = [], False
        spec.version += 1
        state.pending_fields, state.confirming = [], []
        audit(ctx, state, "select_stone_type", "policy", "customer chose one of the offered stone types",
              {"candidates": candidates, "selected": mentioned[0]},
              {"stone_type": mentioned[0]}, 1.0, 0)
        return True
    _ask_stone_type_choice(ctx, state, clarify_both=spec.stone_type_both_clarify)
    return True


def _handle_stone_price_comparison(ctx: ToolContext, state: CaseState, text: str) -> bool:
    spec = state.spec
    if spec is None or len(spec.stone_type_candidates) < 2:
        return False
    normalized = rules.prepare(text)
    asks_about_price = re.search(r"\b(?:price|cost|expensive|cheaper|affordable)\b", normalized)
    asks_to_compare = re.search(
        r"\b(?:difference|compare|comparison|between|more|less|cheaper|higher|lower|vs|versus)\b",
        normalized,
    )
    budget = rules.extract_budget(text)
    if not asks_about_price or not asks_to_compare or budget is None:
        return False

    spec.budget_aed.value = budget
    spec.budget_aed.confidence = CONF_STATED
    spec.budget_aed.source = Source.TEXT
    spec.budget_aed.hedged = False
    spec.budget_scope = rules.extract_budget_scope(text)
    candidates = spec.stone_type_candidates[:2]
    labels = _STONE_LABELS.get(state.language, _STONE_LABELS["en"])
    stone_a, stone_b = (labels.get(name, name) for name in candidates)
    note = (
        f"Customer asks the jeweller to compare {stone_a} and {stone_b} options; "
        "stone choice and placement are not confirmed."
    )
    previous = spec.style_notes.value or ""
    if note not in previous:
        spec.style_notes.value = f"{previous}; {note}" if previous else note
        spec.style_notes.confidence = 1.0
        spec.style_notes.source = Source.CUSTOMER_MODIFICATION
        spec.style_notes.hedged = False
    spec.version += 1
    state.escalation = "customer_stone_price_comparison_requires_jeweller"
    state.pending_fields, state.confirming = [], []
    post_fixed(
        ctx, state, "stone_price_comparison_handover", kind="status",
        stone_a=stone_a, stone_b=stone_b,
        budget=T.format_amount(budget, state.language, places=0),
    )
    audit(ctx, state, "stone_price_comparison_handover", "policy",
          "customer asked to compare ambiguous stone options within a stated budget",
          {"candidates": candidates, "budget_aed": str(budget)},
          {"needs_jeweller": True, "quote_created": False}, 1.0, 0)
    return True


def _wait(ctx: ToolContext, state: CaseState, which: str, by: str, reason: str | None) -> None:
    if (which == WAIT_JEWELLER and state.price_failure and not state.price_notice_sent and not state.approval_requested):
        state.price_notice_sent = True
        post_fixed(ctx, state, "price_pending_jeweller", kind="status")
    state.waiting = "customer" if which == WAIT_CUSTOMER else "jeweller"
    audit(ctx, state, which, by, reason, None, {"waiting_for": state.waiting, "escalation": state.escalation},
          None, 0)


def _post_budget_range_question(ctx: ToolContext, state: CaseState) -> None:
    if len(state.budget_range_candidates) != 2:
        raise ValueError("A budget-range clarification needs exactly two candidate amounts.")
    post_fixed(
        ctx,
        state,
        "budget_range_clarify",
        kind="question",
        budget_low=T.format_amount(Decimal(state.budget_range_candidates[0]), state.language, places=0),
        budget_high=T.format_amount(Decimal(state.budget_range_candidates[1]), state.language, places=0),
    )


def _record_budget_range(state: CaseState, candidates: tuple[Decimal, Decimal]) -> None:
    low, high = sorted(candidates)
    state.budget_range_candidates = [str(low), str(high)]
    state.pending_fields, state.confirming = [], []
    if state.spec is not None:
        state.spec.budget_aed.value = high
        state.spec.budget_aed.confidence = CONF_STATED
        state.spec.budget_aed.source = Source.TEXT
        state.spec.budget_aed.hedged = False
        state.spec.budget_scope = "total"
        state.spec.version += 1
    state.budget_adjustment_pending = False
    state.suggestion = None
    state.details_confirmed = False
    state.budget_warning_fingerprint = None


def _ask_budget_range(ctx: ToolContext, state: CaseState, candidates: tuple[Decimal, Decimal]) -> None:
    if state.spec is not None:
        state.spec.budget_aed.value = None
        state.spec.budget_aed.confidence = 0.0
        state.spec.budget_aed.source = None
        state.spec.budget_aed.hedged = False
        state.spec.budget_scope = "total"
    state.pending_fields, state.confirming = ["budget_range"], []
    state.budget_range_candidates = [str(candidate) for candidate in candidates]
    state.budget_adjustment_pending = False
    state.suggestion = None
    state.details_confirmed = False
    state.budget_warning_fingerprint = None
    _post_budget_range_question(ctx, state)


def _budget_range_answer(text: str, candidates: list[str]) -> Decimal | None:
    amount = rules.parse_answer("budget_aed", text)
    if amount is not None:
        return amount

    normalized = rules.prepare(text).strip(" .!,؟?")
    match = re.fullmatch(
        r"(?:(?:yes|yeah|yep|correct|okay|ok|i\s+mean|i\s+meant|i\s+choose|i\s+prefer|"
        r"choose|prefer|about|around|up\s+to)\s*[, ]*)?"
        r"(?:(?:(?:my|the)\s+)?(?:max(?:imum)?|budget|limit)\s*(?:is|of)?\s*)?"
        r"(?:aed\s*)?(\d[\d,]*(?:\.\d+)?)\s*(k|thousand)?(?:\s*(?:aed|dirhams?))?"
        r"(?:\s+(?:(?:as|is)\s+)?(?:my\s+)?(?:max(?:imum)?|limit))?",
        normalized,
    )
    if not match:
        return None
    amount = Decimal(match.group(1).replace(",", ""))
    if match.group(2):
        amount *= 1000
    elif amount < 100 and amount * 1000 in {Decimal(candidate) for candidate in candidates}:
        amount *= 1000
    return amount if amount >= rules.MIN_PLAUSIBLE_BUDGET else None


def _answer_budget_range(ctx: ToolContext, case: Case, state: CaseState, text: str) -> CaseState:
    amount = _budget_range_answer(text, state.budget_range_candidates)
    if amount is None:
        _post_budget_range_question(ctx, state)
        save_state(ctx, case, state)
        return advance(ctx, state.case_id)

    out = run_tool(
        ctx,
        state,
        "extract_spec",
        {
            "text": f"AED {amount}",
            "language": state.language,
            "existing_spec": state.spec,
            "answering_field": "budget_aed",
        },
        "policy",
        "selected a clarified budget",
    )
    if out is not None:
        apply_result(ctx, state, "extract_spec", out)
        indeterminate = re.search(
            r"\b(?:whatever you recommend|honestly whatever|doesn'?t matter|money isn'?t really an issue)\b",
            rules.prepare(text),
        )
        if indeterminate and state.spec is not None:
            if not state.spec.piece_type.present:
                state.spec.piece_type.value = "ring"
                state.spec.piece_type.confidence = CONF_INFERRED
                state.spec.piece_type.source = Source.DEFAULT
            if not state.spec.metal.present:
                state.spec.metal.value = "gold"
                state.spec.metal.confidence = CONF_INFERRED
                state.spec.metal.source = Source.DEFAULT
        state.pending_fields, state.confirming = [], []
        state.budget_range_candidates = []
        _maybe_warn_budget(ctx, state)
    save_state(ctx, case, state)
    return advance(ctx, state.case_id)


# ------------------------------------------------------------------ entry points
def start_case(ctx: ToolContext, text: str, *, language: str | None = None, image_path: str | None = None,
               customer_id: str | None = None) -> CaseState:
    """Open a case from the customer's first message. Every turn ends with the reply contract (planner/reply.py)."""
    started = _start_case(ctx, text, language=language, image_path=image_path, customer_id=customer_id)
    case, state = load_state(ctx, started.case_id)
    reply.finish_turn(ctx, state, state.spec, 0)
    save_state(ctx, case, state)
    return state


def _start_case(ctx: ToolContext, text: str, *, language: str | None, image_path: str | None,
                customer_id: str | None) -> CaseState:
    now = ctx.now()
    # the words the customer wrote beat the UI toggle (the page sends its default 'en' with an Arabic message)
    lang = detect_language(text, language or "en")
    case_id = next_id(ctx.session, Case, "C", now)
    state = CaseState(case_id=case_id, language=lang, image_path=image_path, last_customer_text=text)
    target_weight = rules.extract_target_weight_g(text)
    if target_weight is not None:
        state.target_weight_g = str(target_weight)
    case = Case(id=case_id, customer_id=customer_id, access_token=secrets.token_urlsafe(16), language=lang, status="open", created_at=now, updated_at=now,
                state_json=state.model_dump(mode="json"),
                photos_json=[{"path": image_path, "expires_at": (now + timedelta(
                    days=ctx.settings.retention_days)).isoformat()}] if image_path else None)
    ctx.session.add(case)
    ctx.session.add(Inbox(case_id=case_id, body=text, image_path=image_path, language=lang, ts=now))
    ctx.session.flush()
    out = run_tool(ctx, state, "extract_spec",
                   {"text": text, "language": lang, "image_path": image_path}, "policy", "intake")
    if out is not None:
        apply_result(ctx, state, "extract_spec", out)
        if target_weight is not None:
            post_fixed(ctx, state, "stock_choice_weight_noted", kind="status", weight=target_weight)
        foreign_budget = bool(
            re.search(r"\b(?:budget|spend|afford|maximum|max)\b|ميزاني", rules.prepare(text))
        )
        if (not image_path and foreign_budget and rules.has_foreign_currency(text)
                and rules.extract_budget(text) is None):
            state.foreign_budget_currency_pending = True
            state.pending_fields, state.confirming = ["budget_currency"], []
            state.waiting = "customer"
            post_fixed(ctx, state, "budget_currency_clarify", kind="question")
            save_state(ctx, case, state)
            _open_with_greeting(ctx, case_id, lang, False)
            return state
        if rules.has_unsupported_uk_ring_size(text):
            state.pending_fields, state.confirming = ["size"], []
            post_fixed(ctx, state, "uk_ring_size_clarify", kind="question")
            save_state(ctx, case, state)
            _open_with_greeting(ctx, case_id, lang, bool(image_path))
            return state
        if (state.spec is not None and state.spec.karat.present
                and state.spec.karat.hedged and not state.spec.piece_type.present
                and not state.spec.karat_candidates):
            state.pending_fields, state.confirming = ["piece_type"], []
            post_fixed(
                ctx, state, "ask_piece_type_with_tentative_karat", kind="question",
                karat_value=format_number(state.spec.karat.value, state.language),
            )
            save_state(ctx, case, state)
            _open_with_greeting(ctx, case_id, lang, bool(image_path))
            return state
        multi_order = rules.extract_multi_piece_sizes(text) if not image_path else None
        if multi_order:
            _ask_multi_order_confirmation(ctx, state, multi_order[0], multi_order[1], text)
            save_state(ctx, case, state)
            _open_with_greeting(ctx, case_id, lang, bool(image_path))
            return state
        semantic_intent = (out if ctx.llm is not None and ctx.settings.llm_provider != "fake"
                           and getattr(out.method, "value", out.method) != "degraded_to_rules" else None)
        if semantic_intent is not None and _is_explicit_custom_made_request(text):
            if not stock_choice.is_collection_browse_request(text):
                semantic_intent.stock_browse = False
                semantic_intent.custom_build = True
        if semantic_intent is not None and semantic_intent.multiple_values:
            multi_value_action = _handle_multiple_values(ctx, state, text, semantic_intent.multiple_values)
            if multi_value_action:
                save_state(ctx, case, state)
                result = state if multi_value_action == "wait" else advance(ctx, case_id)
                _open_with_greeting(ctx, case_id, lang, bool(image_path))
                return result
        budget_range = rules.extract_budget_range(rules.prepare(text)) if not image_path else None
        if budget_range:
            _record_budget_range(state, budget_range)
        else:
            _maybe_warn_budget(ctx, state)
        if image_path:
            acknowledge_photo(ctx, state)
        note_stock_first(ctx, state, semantic_intent, text)
        requested_karats = None if image_path or budget_range else _rate_request_for_turn(
            state, text, None, [], semantic_intent,
        )
        if requested_karats is None and not image_path and not budget_range:
            requested_karats = _karat_rate_request(text, awaiting_karat=False)
        if requested_karats is None and not image_path and not budget_range:
            if re.search(r"\b(?:best value|which karat|compare.*karat)\b", rules.prepare(text)):
                requested_karats = list(KARATS)
        if requested_karats is not None:
            preferred_karat = _pending_karat_preference(text)
            if preferred_karat is not None and state.spec is not None:
                state.spec.karat.value = preferred_karat
                state.spec.karat.confidence = CONF_ANSWER
                state.spec.karat.source = Source.CUSTOMER_ANSWER
                state.spec.karat.hedged = False
                state.spec.version += 1
            _answer_karat_rates(ctx, state, requested_karats)
            state.last_customer_text = None
        else:
            _clarify_karat_pair_selection(
                ctx, state, text,
                semantic_intent.multiple_values if semantic_intent is not None else None,
            )
        guard_kind = None
        if not image_path and not budget_range and requested_karats is None:
            guard_kind = guard.classify(text)
            guard_message(ctx, state, guard_kind, text)
        if requested_karats is None and not image_path and not budget_range and guard_kind is None:
            note_stock_choice_first(ctx, state, semantic_intent)
    save_state(ctx, case, state)
    result = advance(ctx, case_id)
    _open_with_greeting(ctx, case_id, lang, bool(image_path))
    return result


def _open_with_greeting(ctx: ToolContext, case_id: str, language: str, with_photo: bool) -> None:
    """The first reply opens with a short warm line, in the SAME message as the first question (never a separate message of its own).
    Not added to anything that is not a plain question (a hand-over or a refusal keeps its own wording)."""
    from app.messages.greetings import greeting
    first = (ctx.session.query(Outbox).filter_by(case_id=case_id).order_by(Outbox.id).first())
    if first is not None and first.kind == "question" and first.body:
        if with_photo:  # the greeting already thanks them for the photo
            first.body = first.body.removeprefix("Thank you for the photo. ").removeprefix("شكراً على الصورة. ")
        first.body = f"{greeting(case_id, language, with_photo)} {first.body}"
        ctx.session.flush()


def _revise_customer_quote(ctx: ToolContext, state: CaseState, text: str, sku: str | None) -> CaseState:
    from app.approval.edit import CUSTOM, QuoteEdits, edit_quote

    case, _ = load_state(ctx, state.case_id)
    quote_id = state.quote_id
    if not quote_id:
        raise RuntimeError("Cannot revise a customer quote without an active quote.")
    state.pending_fields, state.confirming = [], []
    state.pick_to_confirm = None
    state.stock_step = "done"
    state.stock_choice = "custom" if sku == CUSTOM else "stock"
    state.last_customer_text = text
    save_state(ctx, case, state)
    edit_quote(ctx, quote_id, "customer", QuoteEdits(sku=sku or CUSTOM))
    case, state = load_state(ctx, state.case_id)
    state.last_customer_text = text
    state.waiting = "jeweller"
    post_fixed(ctx, state, "stock_custom_restored" if sku == CUSTOM else "stock_piece_switched", kind="status")
    save_state(ctx, case, state)
    return state


def customer_reply(ctx: ToolContext, case_id: str, text: str, *, image_path: str | None = None) -> CaseState:
    """One customer turn. Whatever path handles it, the reply contract (planner/reply.py) is applied afterwards."""
    case, state = load_state(ctx, case_id)
    before = state.spec.model_copy(deep=True) if state.spec is not None else None
    after_id = reply.last_outbox_id(ctx, case_id)
    state.turn_start_outbox_id, state.turn_start_spec = after_id, _turn_marker(state)
    save_state(ctx, case, state)
    _customer_reply(ctx, case_id, text, image_path=image_path)
    case, state = load_state(ctx, case_id)
    reply.finish_turn(ctx, state, before, after_id)
    save_state(ctx, case, state)
    return state


def _customer_reply(ctx: ToolContext, case_id: str, text: str, *, image_path: str | None = None) -> CaseState:
    case, state = load_state(ctx, case_id)
    conversation_history = recent_conversation(ctx.session, case_id)
    received_at = ctx.now()
    ctx.session.add(Inbox(case_id=case_id, body=text, image_path=image_path, language=state.language, ts=received_at))
    if detect_language(text, state.language) == "ar":
        state.language = "ar"
    if (state.last_unanswered_question is not None
            and _question_key(text) != state.last_unanswered_question):
        state.last_unanswered_question = None
        state.repeated_unanswered_question = False
    state.last_customer_text = text
    if state.reference_options and not image_path and not stock_choice.is_collection_browse_request(text):
        preferred = stock_choice.parse_pick(text, state.reference_options)
        named = next((o for o in state.reference_options if o["sku"] == preferred
                      and stock_choice._name_in(o, rules.prepare(text))), None)
        if named is not None:
            name = (named.get("name_ar") if state.language == "ar" else named.get("name_en")) or named["sku"]
            state.reference_options = []
            state.escalation = "customer_prefers_stock_piece"
            if state.spec is not None:
                state.spec.style_notes.value = f"Customer would rather have stock piece {named['sku']} ({name})."[:300]
                state.spec.style_notes.confidence, state.spec.style_notes.source = 1.0, Source.CUSTOMER_MODIFICATION
            post_fixed(ctx, state, "stock_reference_pick", kind="help", piece=name)
            save_state(ctx, case, state)
            return advance(ctx, case_id)
    if state.foreign_budget_currency_pending:
        budget = rules.extract_budget(text)
        if budget is None and not rules.has_foreign_currency(text):
            budget = rules.parse_answer("budget_aed", text)
        if budget is None:
            state.pending_fields, state.confirming = ["budget_currency"], []
            post_fixed(ctx, state, "budget_currency_clarify", kind="question")
            save_state(ctx, case, state)
            return state
        if state.spec is None:
            state.spec = Spec(language=state.language)
        state.spec.budget_aed.value = budget
        state.spec.budget_aed.confidence = CONF_ANSWER
        state.spec.budget_aed.source = Source.CUSTOMER_ANSWER
        state.spec.budget_aed.hedged = hedge.hedged_tokens(
            text, hedge.tokens_for("budget_aed", budget), soft=False,
        ) is True
        state.spec.budget_scope = rules.extract_budget_scope(text)
        state.foreign_budget_currency_pending = False
        state.pending_fields, state.confirming = [], []
    target_weight = rules.extract_target_weight_g(text)
    if target_weight is not None:
        state.target_weight_g = str(target_weight)
    state.help_chips = False
    if state.approval_followup_pending:
        state.record_approval_followup_message("in", text, received_at, has_image=bool(image_path))
        action = "change_request" if image_path else classify_customer_reply(
            ctx, state.approval_followup_instruction or "", text,
        )
        current_quote_id = state.approval_followup_quote_id
        current_quote = ctx.session.get(QuoteRow, current_quote_id) if current_quote_id else None
        if action == "proceed_current" and current_quote is not None:
            body = post_fixed(ctx, state, "followup_proceed", kind="status")
            state.record_approval_followup_message("out", body, ctx.now())
            state.finish_approval_followup(current_quote.id, "customer_confirmed", ctx.now())
            state.approval_followup_pending = False
            state.approval_followup_quote_id = None
            state.approval_followup_instruction = None
            state.quote_status = current_quote.status
            state.waiting = "jeweller"
            save_state(ctx, case, state)
            return state
        if action == "decline" and current_quote is not None:
            current_quote.status = "customer_declined"
            current_quote.rejected_reason = "Customer declined after a jeweller follow-up."
            current_quote.approved_by = "Customer"
            current_quote.approved_at = ctx.now()
            body = post_fixed(ctx, state, "followup_declined", kind="status")
            state.record_approval_followup_message("out", body, ctx.now())
            state.finish_approval_followup(current_quote.id, "customer_declined", ctx.now())
            state.approval_followup_pending = False
            state.approval_followup_quote_id = None
            state.approval_followup_instruction = None
            state.quote_status = current_quote.status
            state.waiting, state.finished, state.outcome = None, True, "rejected"
            save_state(ctx, case, state)
            return state
        if action == "question" and current_quote is not None:
            thread = [
                *({"direction": "in", "body": message.body, "ts": message.ts} for message in
                  ctx.session.query(Inbox).filter_by(case_id=case_id).order_by(Inbox.id)),
                *({"direction": "out", "body": message.body, "ts": message.sent_at} for message in
                  ctx.session.query(Outbox).filter_by(case_id=case_id).order_by(Outbox.id)),
            ]
            thread.sort(key=lambda message: message["ts"])
            thread = [{"direction": message["direction"], "body": message["body"]} for message in thread]
            try:
                body = draft_customer_message(
                    ctx, current_quote, state.approval_followup_instruction or "", thread,
                    latest_customer_message=text,
                )
            except FollowupError:
                body = post_fixed(ctx, state, "followup_question_handover", kind="question")
                sent_at = ctx.now()
            else:
                sent_at = ctx.now()
                ctx.session.add(Outbox(
                    case_id=case_id, quote_id=current_quote.id, channel="chat", kind="question",
                    language=state.language, body=body, sent_at=sent_at,
                ))
            state.record_approval_followup_message("out", body, sent_at)
            state.waiting = "customer"
            save_state(ctx, case, state)
            return state
        if action == "clarify" or current_quote is None:
            body = post_fixed(ctx, state, "followup_clarify", kind="question")
            state.record_approval_followup_message("out", body, ctx.now())
            state.waiting = "customer"
            save_state(ctx, case, state)
            return state
        if action == "change_request":
            state.finish_approval_followup(
                current_quote.id, "customer_requested_change", ctx.now(),
            )
            current_quote.status = "superseded"
            state.approval_followup_pending = False
            state.approval_followup_quote_id = None
            state.approval_followup_instruction = None
            state.quote_id = None
            state.quote_status = None
            state.approval_requested = False
            state.preview_done = state.sent = False
            state.ticketed = state.watching = False
            state.finished, state.outcome, state.waiting = False, None, None
            state.pending_fields, state.confirming = [], []
            state.details_confirmed = False
            state.budget_warning_fingerprint = None
            state.unclear_streak = 0
    bundle_choice = bool(state.bundle_stage == "sent" and state.bundle_id and not image_path and re.search(
        r"\b(?:take|choose|accept|select|go with)\b|\b(?:stock|custom) one\b|(?:ساخذ|اخذ|اختار|اقبل|اوافق)",
        rules.prepare(text)))
    if (not bundle_choice and not state.foreign_budget_currency_pending
            and (after_quote.applies(ctx, state) or state.bundle_stage == "sent" and state.bundle_id)):
        return after_quote.handle(ctx, case, state, text, image_path=image_path)
    if not image_path and state.bundle_stage == "sent" and state.bundle_id:
        normalized = rules.prepare(text)
        is_bundle_choice = bool(re.search(
            r"\b(?:take|choose|accept|select|go with)\b|\b(?:stock|custom) one\b|"
            r"(?:ساخذ|اخذ|اختار|اقبل|اوافق)",
            normalized,
        ))
        bundle_option = None
        if is_bundle_choice:
            bundle_option = (
                "stock" if re.search(r"\b(?:stock|ready[- ]made|in[- ]stock)\b", normalized)
                or re.search(r"(?:هذه|هذي|هذا)\s+(?:ال)?قطعه", normalized)
                else "custom" if re.search(r"\b(?:custom|bespoke|made to order)\b", normalized)
                or re.search(r"(?:تفصيل|مخصص)", normalized)
                else None
            )
        if bundle_option is not None:
            from app.db.models import QuoteBundle
            from app.watcher.reprice import accept_quote

            bundle = ctx.session.get(QuoteBundle, state.bundle_id)
            if bundle is not None:
                quote_id = bundle.stock_quote_id if bundle_option == "stock" else bundle.custom_quote_id
                accept_quote(ctx, case_id, quote_id)
                case, state = load_state(ctx, case_id)
                post_fixed(ctx, state, "bundle_acceptance_recorded", kind="status", option=bundle_option)
                if re.search(r"\b(?:how long|delivery|deliver|timeline|timeframe|when)\b", normalized):
                    _post_response(ctx, state, "process_answer", text)
                save_state(ctx, case, state)
                return advance(ctx, case_id)
    if not image_path and not state.quote_id:
        multi_order = rules.extract_multi_piece_sizes(text)
        if multi_order:
            _ask_multi_order_confirmation(ctx, state, multi_order[0], multi_order[1], text)
            save_state(ctx, case, state)
            return advance(ctx, case_id)
    if not image_path and state.quote_id and stock_choice.is_custom_switch_request(text):
        current_quote = ctx.session.get(QuoteRow, state.quote_id)
        previous_quote = ctx.session.get(QuoteRow, current_quote.supersedes) if current_quote and current_quote.supersedes else None
        if (current_quote and current_quote.kind == "exact" and current_quote.status in ("draft", "pending_approval")
                and current_quote.request_json and current_quote.request_json.get("sku")
                and previous_quote and previous_quote.kind == "range" and previous_quote.case_id == case_id):
            from app.approval.edit import CUSTOM
            from app.approval.service import in_bundle

            if not in_bundle(ctx.session, current_quote.id):
                return _revise_customer_quote(ctx, state, text, CUSTOM)
    if not image_path and state.quote_id and state.spec is not None:
        current_quote = ctx.session.get(QuoteRow, state.quote_id)
        if (current_quote and current_quote.kind == "range"
                and current_quote.status in ("draft", "pending_approval")
                and current_quote.request_json and not current_quote.request_json.get("sku")
                and not state.bundle_stage):
            options = state.stock_options or (state.stock_offer_sets[-1] if state.stock_offer_sets else [])
            stock_sku = stock_choice.is_stock_switch_request(text, options)
            if stock_sku:
                from app.approval.service import in_bundle

                if not in_bundle(ctx.session, current_quote.id):
                    return _revise_customer_quote(ctx, state, text, stock_sku)
            if (state.stock_step == "pick_answer" and state.pick_to_confirm
                    and confirm.read_reply(text) == "yes"):
                return _revise_customer_quote(ctx, state, text, state.pick_to_confirm)
    recent_answered_topic = state.last_answered_topic
    recent_answered_karats = list(state.last_answered_karats)
    if recent_answered_topic is None:
        recent_answered_karats = _recover_recent_rate_answer(conversation_history)
        if recent_answered_karats:
            recent_answered_topic = "gold_rates"
    state.last_answered_topic = None
    state.last_answered_karats = []
    semantic_llm_enabled = ctx.llm is not None and ctx.settings.llm_provider != "fake"
    stock_pick_reply = (
        state.stock_step == "pick_answer"
        and stock_choice.parse_pick(text, state.stock_options) is not None
    )
    normalized_choice = rules.prepare(text).strip(" .!,؟?")
    if (stock_pick_reply and stock_choice.is_collection_browse_request(text)
            and re.search(r"\b(?:show|see|view|browse|send)\b|وريني|اعرض|ارني", rules.prepare(text))
            and not re.search(r"\b(?:1st|2nd|3rd|first|second|third|sku)\b|الاول|الثاني|الثالث", rules.prepare(text))
            and not any(stock_choice._name_in(o, rules.prepare(text)) for o in state.stock_options)):
        stock_pick_reply = False  # "show me the rose gold ones" is a request to see pieces, not a choice of one
    stock_choice_reply = state.stock_step == "answer" and (
        stock_choice.parse_choice(text) in ("custom", "both")
        or normalized_choice in ("stock", "stock options", "custom", "custom quote", "both")
    )
    semantic_out = None
    if semantic_llm_enabled and not image_path and not state.escalation and not stock_choice_reply:
        suggestion = state.suggestion
        suggestion_words = f"a centre stone of about {suggestion['carat']} carat" if suggestion else None
        missing_fields = set(
            state.spec.needs_question(ctx.settings.ask_below_confidence) if state.spec is not None else []
        )
        semantic_out = run_tool(
            ctx, state, "extract_spec",
            {
                "text": text,
                "language": state.language,
                "existing_spec": state.spec,
                "asked": [field for field in state.pending_fields if field in missing_fields],
                "suggestion": suggestion_words,
                "confirming_fields": state.confirming,
                "conversation_history": conversation_history,
                "recent_answered_topic": recent_answered_topic,
                "recent_answered_karats": recent_answered_karats,
            },
            "policy",
            "interpreted the customer turn before choosing the next action",
        )
    if semantic_out is not None and str(semantic_out.method).endswith("degraded_to_rules"):
        semantic_out, semantic_llm_enabled = None, False
    elif semantic_out is not None and getattr(semantic_out.method, "value", None) == "degraded_to_rules":
        semantic_out, semantic_llm_enabled = None, False
    if (state.stock_step == "pick_answer" and state.stock_options and not image_path and not stock_pick_reply
            and not state.pick_to_confirm and _UNDECIDED.search(rules.prepare(text))
            and not stock_choice.is_collection_browse_request(text) and not rules.extract_karats(rules.prepare(text))
            and not rules.colour_mentions(text) and not re.search(r"size|مقاس|budget|ميزاني|price|سعر", rules.prepare(text))):
        state.stock_reasks += 1
        if state.stock_reasks > 1:  # asked twice and still undecided: a person helps them choose
            state.escalation, state.pending_fields = "customer_unclear_stock_choice", []
            post_fixed(ctx, state, "help_stuck")
        else:
            state.pending_fields = ["stock_pick"]
            post_fixed(ctx, state, "help_pick_again", kind="question")
        save_state(ctx, case, state)
        return advance(ctx, case_id)
    if (semantic_out is not None and stock_pick_reply
            and any(rules.prepare(text).strip(" .!,؟?،") == name
                    for option in state.stock_options for name in stock_choice._names(option))):
        semantic_out = None
        semantic_llm_enabled = False
    if semantic_out is not None and (stock_pick_reply or stock_choice_reply):
        semantic_out.stock_browse = False
    elif semantic_llm_enabled and semantic_out is not None and not semantic_out.stock_browse:
        _recheck_stock_browse_intent(ctx, state, text, conversation_history, semantic_out)
    if (semantic_out is not None and stock_choice.is_availability_question(text)
            and not stock_choice.is_collection_browse_request(text)):
        semantic_out.stock_browse = False
    elif (semantic_out is not None and not stock_choice.is_collection_browse_request(text)
          and (_is_context_recap_request(text) or _is_ordering_process_question(text)
               or _is_ring_size_fit_question(text) or _is_other_colour_question(text)
               or _is_platinum_availability_question(text)
               or re.search(r"\bengrave|engraving\b|opening hours|business hours|open on\b",
                            rules.prepare(text)))):
        semantic_out.stock_browse = False
    if semantic_out is not None and stock_choice.looks_like_a_question(text):
        semantic_out.contains_question = True
        if semantic_out.message_intent in (None, "answer", "unclear"):
            semantic_out.message_intent = "question"
    if (semantic_out is not None
            and _is_explicit_custom_made_request(text)
            and not stock_choice.is_collection_browse_request(text)):
        semantic_out.stock_browse = False
        semantic_out.custom_build = True
    if (semantic_out is not None
            and ((semantic_out.stock_browse and semantic_out.custom_build
                  and not stock_choice.is_collection_browse_request(text))
                 or _explicit_stock_custom_choice_request(text))
            and not semantic_out.requested_all_karats and not semantic_out.requested_karats
            and _prepare_stock_custom_choice_request(ctx, state, text)):
        _apply_browse_context(ctx, state, text, semantic_out)
        save_state(ctx, case, state)
        return advance(ctx, case_id)
    normalized_rate_text = rules.prepare(text)
    direct_rate_request = _karat_rate_request(text, awaiting_karat=(
        "karat" in state.pending_fields or recent_answered_topic == "gold_rates"
    ))
    if direct_rate_request is None:
        if re.search(r"\b(?:other|remaining|all)\s+karats?\b|اسعار\s+(?:الع?يارات|العيارات)|كل\s+العيارات", normalized_rate_text):
            direct_rate_request = [24, 21, 18, 14, 9]
        elif re.search(r"\b(?:best value|which karat|compare.*karat)\b", normalized_rate_text):
            direct_rate_request = list(KARATS)
        elif (state.spec is not None and state.spec.karat.present
              and re.search(r"\b(?:rate|price|cost|per gram|going)\b|سعر|اسعار|الغرام|للجرام|للغرام", normalized_rate_text)
              and not re.search(r"\b(?:final|total|ring|piece|custom|quote|difference|compare|budget)\b|نهائي|المجموع|خاتم|قطعة|الفرق|ميزانية", normalized_rate_text)):
            direct_rate_request = [state.spec.karat.value]
    if (state.stock_step in ("answer", "pick_answer") and not image_path
            and not stock_choice.is_collection_browse_request(text)
            and len(set(rules.extract_karats(rules.prepare(text))
                        or rules.extract_karat_alternatives(rules.prepare(text), bare=True))) >= 1
            and len(set(rules.extract_karat_alternatives(rules.prepare(text), bare=True)
                        or rules.extract_karats(rules.prepare(text)))) >= 2
            and stock_choice.parse_pick(text, [{**o, "karat": None} for o in state.stock_options]) is None):
        if state.stock_step == "answer":  # the question is put again once the karat is settled
            state.stock_step, state.stock_choice, state.match_done = None, None, False
            state.stock_choice_first, state.defer_to_stock = False, False
        else:
            state.stock_step, state.stock_choice, stock_pick_reply = "done", "custom", False
            stock_choice.force_custom(state)
        state.pending_fields, state.confirming = ["karat"], []  # the message is read as an answer about the karat
        state.stock_options, state.stock_option_queue = [], []
        prepared = rules.prepare(text)
        offered = rules.extract_karat_alternatives(prepared, bare=True)
        if (len(offered) == 2 and state.spec is not None and not rules.wants_both(prepared)
                and not re.search(r"price|cost|rate|quote|سعر|اسعار", prepared)):
            _clarify_karat_pair_selection(ctx, state, text, [RawMultipleValues(
                field="karat", values=[str(k) for k in offered], relation="alternatives")])
            state.pending_fields = []
            save_state(ctx, case, state)
            return advance(ctx, case_id)
    explicit_browse = stock_choice.is_collection_browse_request(text) and not (
        state.stock_step == "answer"  # the "Stock options" chip answers the three-way question
        and re.search(r"stock options|خيارات المخزون", rules.prepare(text)))
    browse_recovery = _is_browse_recovery_turn(text) and _has_recent_browse_request(conversation_history)
    product_availability = stock_choice.is_product_availability_request(text)
    gemstone_mention = re.search(
        r"\b(sapphires?|rub(?:y|ies)|emeralds?|pearls?|moissanite)\b", rules.prepare(text),
    )
    gemstone_availability = bool(
        stock_choice.is_inventory_request(text) and gemstone_mention
        and re.search(r"\binstead\b", rules.prepare(text))
    )
    if re.search(r"\bsapphire|\bsapphires?\b|سفير|صفير", rules.prepare(text)) and re.search(r"\binstead\b|بدلا|بدل", rules.prepare(text)):
        if state.spec is not None:
            centre = state.spec.centre_stone()
            if centre is None:
                centre = StoneSpec(type="sapphire", role="center")
                state.spec.stones.value = [centre, *(state.spec.stones.value or [])]
            else:
                centre.type = "sapphire"
                centre.set_field("type", CONF_ANSWER, Source.CUSTOMER_ANSWER.value)
            state.spec.version += 1
            state.spec.sync_stones()
        post_fixed(ctx, state, "stone_substitution_answer", kind="status", stone="sapphire")
        save_state(ctx, case, state)
        return state
    if ((explicit_browse or browse_recovery or gemstone_availability or product_availability)
            and not stock_pick_reply and not stock_choice_reply
            and not (stock_choice.is_availability_question(text)
                     and not explicit_browse and not gemstone_availability and not product_availability)):
        if semantic_out is not None:
            semantic_out.stock_browse = True
            _apply_browse_context(ctx, state, text, semantic_out)
        if direct_rate_request is not None:  # "what's 22K today, and show me what you have": both are answered
            _answer_karat_rates(ctx, state, direct_rate_request)
        if browse_recovery and not re.fullmatch(r"[.…\s]{1,6}", text or ""):
            post_fixed(ctx, state, "browse_recovery_apology", kind="status")
        result = _handle_stock_browse_request(ctx, case, state, text)
        if gemstone_availability and not result.stock_options:
            stone = gemstone_mention.group(1).rstrip("s") if gemstone_mention else "stone"
            stone = {"rubie": "ruby", "moissenaite": "moissanite"}.get(stone, stone)
            post_fixed(ctx, result, "stone_substitution_answer", kind="status", stone=stone)
            save_state(ctx, case, result)
        return result
    if (semantic_out is not None and semantic_out.stock_browse
            and not semantic_out.requested_all_karats and not semantic_out.requested_karats):
        if semantic_out.multiple_values:
            multi_value_action = _handle_multiple_values(ctx, state, text, semantic_out.multiple_values)
            if multi_value_action:
                save_state(ctx, case, state)
                return state if multi_value_action == "wait" else advance(ctx, case_id)
        _apply_browse_context(ctx, state, text, semantic_out)
        result = _handle_stock_browse_request(ctx, case, state, text)
        if (semantic_out.contains_question and semantic_out.question_topic not in ("options", "gold_rates")
                and not state.escalation):
            _respond_to_message(ctx, state, text, semantic_out)
            save_state(ctx, case, state)
        return result
    if _is_pause_request(text):
        post_fixed(ctx, state, "pause_ack", kind="status")
        state.waiting = "customer"
        save_state(ctx, case, state)
        return state
    if (_is_recorded_value_challenge(text) and state.spec is not None
            and state.spec.karat.present):
        post_fixed(ctx, state, "recorded_value_check", kind="status",
                   karat=state.spec.karat.value)
        state.pending_fields = _pending_fields_still_unanswered(
            state, state.pending_fields, ctx.settings.ask_below_confidence,
        )
        state.waiting = "customer"
        save_state(ctx, case, state)
        return state
    if _is_ordering_process_question(text):
        post_fixed(ctx, state, "ordering_process_answer", kind="status")
        state.pending_fields = _pending_fields_still_unanswered(
            state, state.pending_fields, ctx.settings.ask_below_confidence,
        )
        save_state(ctx, case, state)
        return advance(ctx, case_id)
    rate_answered = False
    requested_karats = None if image_path or state.escalation or stock_choice_reply else _rate_request_for_turn(
        state, text, recent_answered_topic, recent_answered_karats, semantic_out,
    )
    if (requested_karats is None and not image_path and not stock_choice_reply
            and not _is_multi_karat_product_quote_request(state, text)):  # "both prices" for their piece is a quote, not a rate list
        requested_karats = direct_rate_request
    if (requested_karats is None and not stock_choice_reply and state.spec is not None
            and state.spec.karat.present
            and re.search(r"\b(?:price|cost|rate|market|per gram)\b|سعر|اسعار|الغرام|للجرام|للغرام", rules.prepare(text))
            and re.search(r"\b(?:it|that one|that purity)\b", rules.prepare(text))
            and not rules.extract_karats(text)
            and not re.search(r"\b(?:final|total|ring|piece|custom|quote|difference|compare|comparison|budget|all|every)\b|نهائي|المجموع|خاتم|قطعة|الفرق|ميزانية|كل|جميع", rules.prepare(text))):
        requested_karats = [state.spec.karat.value]
    if requested_karats is not None:
        pending_before_understanding = state.pending_fields[:]
        if semantic_out is not None:
            apply_result(ctx, state, "extract_spec", semantic_out)
        _confirm_yes_pending_fields(
            ctx, state, text,
            semantic_out.confirmed_fields if semantic_out is not None else None,
        )
        if ("confirm" in state.pending_fields
                and _affirmative_confirmation_is_clear(text)):
            state.details_confirmed = True
            state.pending_fields = [field for field in state.pending_fields if field != "confirm"]
            state.confirming = []
        preferred_karat = _pending_karat_preference(text)
        if preferred_karat is not None and state.spec is not None:
            state.spec.karat.value = preferred_karat
            state.spec.karat.confidence = CONF_ANSWER
            state.spec.karat.source = Source.CUSTOMER_ANSWER
            state.spec.karat.hedged = False
            state.spec.version += 1
            audit(ctx, state, "capture_karat_preference", "policy",
                  "recorded the stated preference while answering a karat-price comparison",
                  {"karat": preferred_karat}, {"karat": preferred_karat}, CONF_ANSWER, 0)
        if ("confirm" in pending_before_understanding
                and _affirmative_confirmation_is_clear(text)):
            post_fixed(ctx, state, "confirmation_acknowledged", kind="status")
        rate_answered = _answer_karat_rates(
            ctx, state, requested_karats,
            repeated=(recent_answered_topic == "gold_rates" and recent_answered_karats == requested_karats),
        )
        if state.escalation:
            save_state(ctx, case, state)
            return advance(ctx, case_id)
        if semantic_out is not None and semantic_out.stock_browse:
            _apply_browse_context(ctx, state, text, semantic_out)
            return _handle_stock_browse_request(ctx, case, state, text)
        if not _explicit_karat_choice(text, requested_karats):
            state.pending_fields = _pending_fields_still_unanswered(
                state, [
                    field for field in pending_before_understanding
                    if field != "karat" or recent_answered_topic == "gold_rates" or field in state.confirming
                ],
                ctx.settings.ask_below_confidence,
            )
            if ("confirm" in pending_before_understanding
                    and _affirmative_confirmation_is_clear(text)):
                state.details_confirmed = True
                state.pending_fields = [field for field in state.pending_fields if field != "confirm"]
                state.confirming = []
            state.unclear_streak = 0
            state.last_customer_text = None
            save_state(ctx, case, state)
            return advance(ctx, case_id)
    if semantic_out is not None and semantic_out.multiple_values:
        multi_value_action = _handle_multiple_values(ctx, state, text, semantic_out.multiple_values)
        if multi_value_action:
            save_state(ctx, case, state)
            return state if multi_value_action == "wait" else advance(ctx, case_id)
    if semantic_out is not None and (
        semantic_out.stock_browse
        or (semantic_out.question_topic == "options" and stock_choice.is_collection_browse_request(text)
            and state.pending_fields and not stock_pick_reply
            and not stock_choice_reply
            and not semantic_out.requested_all_karats and not semantic_out.requested_karats)
    ):
        _apply_browse_context(ctx, state, text, semantic_out)
        return _handle_stock_browse_request(ctx, case, state, text)
    if semantic_out is not None and (semantic_out.contains_question or semantic_out.message_intent == "question"):
        before_question = _fingerprint(state.spec)
        apply_result(ctx, state, "extract_spec", semantic_out)
        _clarify_karat_pair_selection(ctx, state, text, semantic_out.multiple_values)
        _confirm_yes_pending_fields(ctx, state, text, semantic_out.confirmed_fields)
        if "confirm" in state.pending_fields:
            confirmation = confirm.read_reply(text)
            if confirmation in ("yes", "flexible", "fixed"):
                state.details_confirmed = True
                state.pending_fields = [field for field in state.pending_fields if field != "confirm"]
                state.confirming = []
                if confirmation != "yes" and state.spec is not None:
                    state.spec.budget_flex = confirmation
            elif confirmation == "change":
                state.details_confirmed = False
                state.pending_fields = [field for field in state.pending_fields if field != "confirm"]
                state.pending_fields.append("confirm_change")
                state.confirming = []
        if "confirm" in state.pending_fields or "confirm_change" in state.pending_fields:
            fixed, changed = apply_corrections(state.spec, text)
            if changed:
                state.spec = fixed.refresh(ctx.settings.ask_below_confidence, ctx.settings.flag_below_confidence)
                audit(ctx, state, "apply_corrections", "policy", "customer corrected: " + ", ".join(changed), None,
                      {"changed": changed}, None, 0)
            if _fingerprint(state.spec) != before_question:  # the details changed: they are read back afresh
                state.details_confirmed = False
                state.pending_fields = [f for f in state.pending_fields if f not in ("confirm", "confirm_change")]
                state.confirming = []
                state.confirm_attempts = max(0, state.confirm_attempts - 1)
        if _is_second_piece_request(text) and state.spec is not None and state.spec.size.present:
            size = format_number(state.spec.size.value.number, state.language)
            post_fixed(ctx, state, "second_piece_size", kind="question", size=size)
            state.pending_fields, state.confirming = ["partner_ring_size"], []
            state.details_confirmed = False
            state.waiting = "customer"
            save_state(ctx, case, state)
            return state
        if _is_platinum_availability_question(text) or _is_other_colour_question(text):
            _respond_to_message(ctx, state, text, semantic_out)
            state.waiting = "customer"
            save_state(ctx, case, state)
            return state
        if _fingerprint(state.spec) != before_question:
            _maybe_warn_budget(ctx, state)
        responded = _respond_to_message(ctx, state, text, semantic_out)
        state.pending_fields = _pending_fields_still_unanswered(
            state, state.pending_fields, ctx.settings.ask_below_confidence,
        )
        state.confirming = [field for field in state.confirming if field in state.pending_fields]
        state.unclear_streak = 0
        save_state(ctx, case, state)
        if not responded and _is_browse_recovery_turn(text):
            post_fixed(ctx, state, "repetition_apology", kind="status")
            save_state(ctx, case, state)
            return state
        return advance(ctx, case_id)
    if "budget_range" in state.pending_fields and not image_path:
        return _answer_budget_range(ctx, case, state, text)
    budget_range = rules.extract_budget_range(rules.prepare(text)) if not image_path else None
    if budget_range:
        for field in state.pending_fields:
            if field not in policy.OPTIONAL_FIELDS and field not in ("confirm", "confirm_change"):
                state.ask_attempts[field] = max(0, state.ask_attempts.get(field, 0) - 1)
        _record_budget_range(state, budget_range)
        save_state(ctx, case, state)
        return advance(ctx, case_id)
    if not image_path and _wants_two_separate_pieces(state, text):
        _handoff_two_karat_pieces(ctx, state)
        save_state(ctx, case, state)
        return advance(ctx, case_id)
    if "multi_order_confirm" in state.pending_fields and not image_path:
        if rules.is_affirmative(text) and not hedge.message_hedged(text):
            _handoff_multi_order(ctx, state)
        else:
            state.pending_fields = ["multi_order_details"]
            post_fixed(ctx, state, "multi_order_correct", kind="question")
        save_state(ctx, case, state)
        return advance(ctx, case_id)
    if "multi_order_details" in state.pending_fields and not image_path:
        parsed_order = rules.extract_multi_piece_sizes(text)
        if parsed_order is not None:
            count, sizes = parsed_order
            _ask_multi_order_confirmation(ctx, state, count, sizes, text)
        else:
            post_fixed(ctx, state, "multi_order_correct", kind="question")
        save_state(ctx, case, state)
        return advance(ctx, case_id)
    if "partner_ring_size" in state.pending_fields and not image_path:
        second_size = rules.extract_size(f"size {text}", "ring")
        if second_size is not None and state.spec is not None and state.spec.size.present:
            _ask_multi_order_confirmation(
                ctx, state, 2, [state.spec.size.value.number, second_size.number], text,
            )
        else:
            post_fixed(ctx, state, "second_piece_size", kind="question",
                       size=format_number(state.spec.size.value.number, state.language)
                       if state.spec is not None and state.spec.size.present else "")
        save_state(ctx, case, state)
        return advance(ctx, case_id)
    if "stone_type" in state.pending_fields and state.spec and state.spec.stone_type_candidates and not image_path:
        if _handle_stone_price_comparison(ctx, state, text):
            save_state(ctx, case, state)
            return advance(ctx, case_id)
        if _handle_stone_type_choice(ctx, state, text):
            save_state(ctx, case, state)
            return advance(ctx, case_id)
    if "size" in state.pending_fields and not image_path:
        parsed_order = rules.extract_multi_piece_sizes(text)
        if parsed_order is not None:
            count, sizes = parsed_order
            _ask_multi_order_confirmation(ctx, state, count, sizes, text)
            save_state(ctx, case, state)
            return advance(ctx, case_id)
    if ("stone_type" in state.pending_fields and state.image_path and not image_path
            and rules.wants_detail_later(rules.prepare(text))):
        state.photo_stone_reasks += 1
        if state.photo_stone_reasks > 1:
            state.escalation = "customer_stone_type_unconfirmed"
            state.pending_fields = []
            post_fixed(ctx, state, "stone_type_handover")
        else:
            post_fixed(ctx, state, "stone_type_photo", kind="question")
        save_state(ctx, case, state)
        return advance(ctx, case_id)
    if ("stone_carat" in state.pending_fields and not image_path
            and rules.refers_to_photo(rules.prepare(text))
            and not any(photo.get("path") and photo.get("expires_at")
                        and datetime.fromisoformat(photo["expires_at"]) > received_at
                        and Path(photo["path"]).is_file()
                        for photo in case.photos_json or [])):
        post_fixed(ctx, state, "stone_size_reference_missing", kind="question")
        save_state(ctx, case, state)
        return advance(ctx, case_id)
    if "quantity_confirm" in state.pending_fields and not image_path:
        normalized = rules.prepare(text)
        negative = re.search(r"\b(?:no|nope|not quite|something else)\b|لا|ليس هذا", normalized)
        refers_to_stones = re.search(r"\b(?:stone|stones|diamond|diamonds|ruby|sapphire|emerald|pearl)s?\b|أحجار|حجر", normalized)
        says_complete_pieces = (
            stock_choice.requested_quantity(text) == state.pending_quantity_confirmation
            and re.search(r"\b(?:piece|ring|copy|copies|full|complete|entire)\b", normalized)
        )
        if ((rules.is_affirmative(text) and not refers_to_stones and not negative) or says_complete_pieces) \
                and not hedge.message_hedged(text):
            quantity = state.pending_quantity_confirmation
            state.pending_fields = []
            state.pending_quantity_confirmation = state.pending_quantity_confidence = None
            if quantity is not None:
                handoff_quantity_request(ctx, state, None, quantity)
        elif negative or refers_to_stones:
            state.pending_fields = ["quantity_clarification"]
            post_fixed(ctx, state, "quantity_target_clarify",
                       count=format_number(state.pending_quantity_confirmation or 0, state.language),
                       piece=_piece_label(state))
        else:
            post_fixed(ctx, state, "quantity_confirm_clear" if (state.pending_quantity_confidence or 1) < COUNT_CONTEXT_THRESHOLD
                       else "quantity_confirm_readback",
                       count=format_number(state.pending_quantity_confirmation or 0, state.language),
                       piece=_piece_label(state))
        save_state(ctx, case, state)
        return advance(ctx, case_id)
    if "quantity_clarification" in state.pending_fields and not image_path:
        # Do not infer the referent from a denial. Keep the quote path paused until the count is explicit.
        count = stock_choice.requested_quantity(text)
        if count is not None and re.search(r"\b(?:piece|ring|copy|copies|full|complete|entire)\b", rules.prepare(text)):
            state.pending_fields = []
            state.pending_quantity_confirmation = state.pending_quantity_confidence = None
            handoff_quantity_request(ctx, state, None, count)
        else:
            post_fixed(ctx, state, "quantity_target_clarify",
                       count=format_number(state.pending_quantity_confirmation or 0, state.language),
                       piece=_piece_label(state))
        save_state(ctx, case, state)
        return advance(ctx, case_id)
    if state.escalation and str(state.escalation).startswith("customer_") and not state.quote_id and text.strip():
        added = run_tool(ctx, state, "extract_spec",
                         {"text": text, "language": state.language, "existing_spec": state.spec}, "policy",
                         "recorded what the customer added while the jeweller has the request")
        if added is not None:
            apply_result(ctx, state, "extract_spec", added)
        post_fixed(ctx, state, "handover_wait")  # already with the jeweller: say so instead of staying silent
        state.help_chips = False
        save_state(ctx, case, state)
        return advance(ctx, case_id)
    advised = next((f for f in state.pending_fields if f in ("karat", "colour")), None)
    if (advised and state.spec is not None and state.spec.is_missing(advised) and not image_path and len(text.split()) <= 10 and rules.wants_detail_later(rules.prepare(text)) and not re.search(r"size|مقاس|budget|ميزاني|price|سعر", rules.prepare(text))
            and not rules.extract_karat(rules.prepare(text)) and rules.parse_answer("colour", text) is None):
        # "idk" to the karat or the colour: a short piece of advice and the same choices, not "sorry, I didn't catch that". A second
        # "idk" is handed to the jeweller, who advises in person.
        budget = rules.extract_budget(text)
        if budget is not None and not state.spec.budget_aed.present:
            out = run_tool(
                ctx, state, "extract_spec",
                {"text": f"AED {budget}", "language": state.language, "existing_spec": state.spec},
                "policy", "captured a budget volunteered with an unanswered karat",
            )
            if out is not None:
                apply_result(ctx, state, "extract_spec", out)
                state.spec.budget_scope = rules.extract_budget_scope(text)
        if advised in state.advised:
            state.escalation = "customer_did_not_answer:" + advised
            post_fixed(ctx, state, "help_handover")
            state.pending_fields, state.confirming = [], []
        else:
            state.advised.append(advised)
            post_fixed(ctx, state, "advice_karat" if advised == "karat" else "advice_colour", karat_a=22, karat_b=18)
            _reask(state)
            state.last_customer_text = None
        save_state(ctx, case, state)
        return advance(ctx, case_id)
    uncertainty_answers_hedged_field = _is_uncertainty_reply_for_hedged_field(state, text)
    kind = None if image_path or uncertainty_answers_hedged_field or stock_pick_reply or stock_choice_reply else guard.classify(text)
    if kind:  # they asked for something we do not do, or for a person: say so briefly and give them choices
        _confirm_yes_pending_fields(
            ctx, state, text,
            semantic_out.confirmed_fields if semantic_out is not None else None,
        )
        guard_message(ctx, state, kind, text)
        if kind == "human":
            state.confirming, state.pending_fields = [], []
        elif state.pending_fields and state.stock_step not in ("answer", "pick_answer"):
            _reask(state)  # the open question is asked again after the message (it is not counted against the customer)
            state.last_customer_text = None  # ...and does not respond to it: the wording model must not answer what we cannot
        save_state(ctx, case, state)
        return advance(ctx, case_id)
    if state.pick_disambiguation_number is not None and not image_path:
        handle_pick_disambiguation(ctx, state, text)
        save_state(ctx, case, state)
        return advance(ctx, case_id)
    if state.pick_to_confirm and state.stock_step == "pick_answer" and not image_path:
        spec_before_pick = _fingerprint(state.spec)
        if handle_pick_confirmation(ctx, state, text):
            if _fingerprint(state.spec) != spec_before_pick:
                _maybe_warn_budget(ctx, state)
            save_state(ctx, case, state)
            return advance(ctx, case_id)
    if state.stock_step == "pick_answer" and state.stock_options and not image_path:
        if "stock_more_confirmation" in state.pending_fields:
            if rules.is_affirmative(text):
                state.pending_fields, state.confirming = ["stock_pick"], []
                refine_stock_search(ctx, state, "show more options")
            elif re.match(r"^(?:no|nope|not now|لا|كلا)\b", rules.prepare(text).strip()):
                state.pending_fields, state.confirming = ["stock_pick"], []
                post_fixed(ctx, state, "stock_more_keep", kind="question")
            elif refine_stock_search(ctx, state, text):
                pass
            else:
                post_fixed(ctx, state, "stock_not_satisfied_more", kind="question")
            save_state(ctx, case, state)
            return advance(ctx, case_id)
        sku = stock_choice.parse_pick(text, state.stock_options)
        quantity = stock_choice.requested_quantity(text)
        if quantity is not None:
            target = sku if sku and sku != "custom" else None
            if target:
                handoff_quantity_request(ctx, state, target, quantity)
            else:
                state.pick_requested_quantity = quantity
                state.pending_fields = ["stock_pick"]
                post_fixed(ctx, state, "pick_quantity_choose_piece", kind="question",
                           count=format_number(quantity, state.language))
            save_state(ctx, case, state)
            return advance(ctx, case_id)
        if sku and sku != "custom" and _is_customization_request(text):
            if _is_side_stone_request(text):
                if _side_stone_count_is_ambiguous(text):
                    _ask_pick_customization(ctx, state, sku, text)
                else:
                    state.pick_customization_note = text.strip()[:300]
                    state.pick_to_confirm = sku
                    _handoff_pick_customization(ctx, state, sku, "")
                save_state(ctx, case, state)
                return advance(ctx, case_id)
            fixed, _ = customize_from_piece(ctx, state, sku, text)
            if fixed is None:
                _ask_pick_customization(ctx, state, sku, text)
                save_state(ctx, case, state)
                return advance(ctx, case_id)
        ambiguous_number = stock_choice.ambiguous_pick_number(text, state.stock_options)
        if ambiguous_number is not None:
            ask_pick_number_clarification(ctx, state, ambiguous_number)
            save_state(ctx, case, state)
            return advance(ctx, case_id)
        if state.pick_requested_quantity is not None and sku:
            handoff_quantity_request(ctx, state, None if sku == "custom" else sku, state.pick_requested_quantity)
            save_state(ctx, case, state)
            return advance(ctx, case_id)
        if sku and sku != "custom":
            fixed, changed = customize_from_piece(ctx, state, sku, text)
            if fixed is None and state.stock_choice == "stock":
                # a plain pick: read the piece and its exact price back and ask before anything goes to the jeweller
                ask_pick_confirmation(ctx, state, sku)
                save_state(ctx, case, state)
                return advance(ctx, case_id)
            if fixed is not None:  # "the 2nd one, but in 22K": not the stock piece as it is; a custom piece, confirmed before it is quoted
                state.spec = fixed.refresh(ctx.settings.ask_below_confidence, ctx.settings.flag_below_confidence)
                state.stock_choice, state.stock_step = "custom", "done"
                stock_choice.force_custom(state)
                _maybe_warn_budget(ctx, state)
                state.details_confirmed, state.confirm_attempts, state.pending_fields, state.confirming = False, 0, [], []
                # a new custom piece: whatever is still open (the size, usually) is asked afresh, even if it was asked twice while the
                # customer was choosing between stock and custom; otherwise the case is handed over without a single question
                state.ask_attempts = {f: 0 for f in state.ask_attempts}
                state.unclear_streak, state.defer_to_stock, state.escalation = 0, False, None
                audit(ctx, state, "customize_from_piece", "policy", f"picked {sku} with changes: " + ", ".join(changed), None,
                      {"sku": sku, "changed": changed}, None, 0)
                save_state(ctx, case, state)
                return advance(ctx, case_id)
        elif not sku and refine_stock_search(ctx, state, text):
            save_state(ctx, case, state)
            return advance(ctx, case_id)
    if "confirm" in state.pending_fields and not image_path:
        interpreted_count = stock_choice.quantity_interpretation(text)
        if interpreted_count is not None:
            quantity, confidence = interpreted_count
            state.pending_quantity_confirmation = quantity
            state.pending_quantity_confidence = confidence
            state.pending_fields = ["quantity_confirm"]
            state.confirming = []
            post_fixed(ctx, state, "quantity_confirm_clear" if confidence < COUNT_CONTEXT_THRESHOLD
                       else "quantity_confirm_readback",
                       count=format_number(quantity, state.language), piece=_piece_label(state), kind="question")
            save_state(ctx, case, state)
            return advance(ctx, case_id)
    if "confirm" in state.pending_fields and not image_path:  # the read-back before the quote
        res = confirm.read_reply(text)
        if res in (None, "change"):
            fixed, changed = apply_corrections(state.spec, text)  # "no, make it 22K" is a correction, not just a "no"
            if changed:
                state.spec = fixed.refresh(ctx.settings.ask_below_confidence, ctx.settings.flag_below_confidence)
                state.details_confirmed, state.pending_fields, state.confirming, state.unclear_streak = False, [], [], 0
                audit(ctx, state, "apply_corrections", "policy", "customer corrected: " + ", ".join(changed), None, {"changed": changed}, None, 0)
                if _offer_budget_fit_adjustment(ctx, state, text):
                    save_state(ctx, case, state)
                    return advance(ctx, case_id)
                _maybe_warn_budget(ctx, state)
                save_state(ctx, case, state)
                return advance(ctx, case_id)
        if res in ("yes", "flexible", "fixed"):
            state.details_confirmed, state.pending_fields, state.confirming = True, [], []
            if res != "yes" and state.spec is not None:
                state.spec.budget_flex = res  # the jeweller is told whether the customer's number is firm
            if state.spec is not None and re.search(r"cheaper|lower (?:the )?price|discount|reduce|less expensive|negotiat|bargain|better price", rules.prepare(text)):
                # "yes, but can you do it cheaper": we cannot promise a price; the jeweller sees the request next to the quote
                state.spec.style_notes.value, state.spec.style_notes.confidence = "The customer asked whether the price can be lower.", 1.0
                state.spec.style_notes.source, state.spec.style_notes.hedged = Source.CUSTOMER_MODIFICATION, False
            centre = state.spec.centre_stone() if state.spec is not None else None
            if (centre is not None and centre.carat_each is not None
                    and re.search(r"\b(?:smaller|less|cheaper)\b", rules.prepare(text))):
                _post_response(
                    ctx, state, "carat_comparison_offer", text,
                    carat=format_number(centre.carat_each, state.language),
                )
            save_state(ctx, case, state)
            return advance(ctx, case_id)
        if res == "change":
            post(ctx, state, "readback_change", kind="question")
            state.pending_fields, state.confirming = ["confirm_change"], []
            save_state(ctx, case, state)
            return advance(ctx, case_id)
    if state.stock_step == "answer" and not image_path:
        quantity = stock_choice.requested_quantity(text)
        if quantity is not None:
            state.pick_requested_quantity = quantity
            state.pending_fields = ["stock_choice"]
            post_fixed(ctx, state, "stock_choice_quantity_clarify", kind="question",
                       count=format_number(quantity, state.language))
            save_state(ctx, case, state)
            return advance(ctx, case_id)
    if (state.stock_step == "answer" and state.stock_options and not image_path
            and len(rules.prepare(text).split()) <= 3):  # a bare number, not "my ring size is US 9"
        ambiguous_number = stock_choice.ambiguous_pick_number(text, state.stock_options)
        if ambiguous_number is not None:
            if state.stock_choice_number_asks:
                state.escalation, state.pending_fields = "customer_unclear_stock_choice", []
                post_fixed(ctx, state, "help_stuck")
            else:
                state.stock_choice_number_asks += 1
                state.pending_fields = ["stock_choice"]
                post_fixed(ctx, state, "stock_choice_number_clarify", kind="question")
            save_state(ctx, case, state)
            return advance(ctx, case_id)
    if ("confirm" in state.pending_fields or "confirm_change" in state.pending_fields) and not image_path:
        fixed, changed = apply_corrections(state.spec, text)  # "no, make it 22K": an explicit correction replaces what was there
        if changed:
            state.spec = fixed.refresh(ctx.settings.ask_below_confidence, ctx.settings.flag_below_confidence)
            _maybe_warn_budget(ctx, state)
            state.details_confirmed, state.pending_fields, state.confirming, state.unclear_streak = False, [], [], 0
            if state.budget_adjustment_pending:
                assessment = _budget_assessment(ctx, state)
                if assessment == "within":
                    state.budget_adjustment_pending = False
                elif assessment in ("over", "at_risk"):
                    state.pending_fields = ["confirm_change"]
                    post_fixed(ctx, state, "budget_adjustment_still_over", kind="question")
                    save_state(ctx, case, state)
                    return advance(ctx, case_id)
            audit(ctx, state, "apply_corrections", "policy", "customer corrected: " + ", ".join(changed), None, {"changed": changed}, None, 0)
            save_state(ctx, case, state)
            return advance(ctx, case_id)
        if "confirm_change" in state.pending_fields:
            state.pending_fields, state.confirming = [], []
        # Otherwise the reply is read as usual below; the details are read back again afterwards.
    budget_suggestion_pending = bool(
        state.budget_adjustment_pending and state.suggestion and "stone_carat" in state.pending_fields
    )
    if budget_suggestion_pending and not image_path and not rules.is_affirmative(text):
        fixed, changed = apply_corrections(state.spec, text)
        if changed:
            state.spec = fixed.refresh(ctx.settings.ask_below_confidence, ctx.settings.flag_below_confidence)
            state.suggestion = None
            state.pending_fields, state.confirming = [], []
            state.details_confirmed = False
            _maybe_warn_budget(ctx, state)
            assessment = _budget_assessment(ctx, state)
            if assessment == "within":
                state.budget_adjustment_pending = False
            elif assessment in ("over", "at_risk"):
                state.pending_fields = ["confirm_change"]
                post_fixed(ctx, state, "budget_adjustment_still_over", kind="question")
                save_state(ctx, case, state)
                return advance(ctx, case_id)
            save_state(ctx, case, state)
            return advance(ctx, case_id)
        if confirm.read_reply(text) == "change":
            state.suggestion = None
            state.pending_fields, state.confirming = ["confirm_change"], []
            post_fixed(ctx, state, "budget_adjustment_what", kind="question")
            save_state(ctx, case, state)
            return advance(ctx, case_id)
    if (state.suggestion and state.spec and state.spec.budget_aed.present
            and "stone_carat" in state.pending_fields
            and _wants_jeweller_size_advice(text)):
        stone = state.spec.centre_stone()
        state.escalation = "customer_requested_stone_size_recommendation"
        state.suggestion, state.pending_fields = None, []
        post_fixed(
            ctx, state, "budget_stone_size_advice_handover", kind="status",
            budget=T.format_amount(state.spec.budget_aed.value, state.language, places=0),
            stone=_STONE_LABELS.get(state.language, _STONE_LABELS["en"]).get(stone.type, "stone") if stone else "stone",
        )
        save_state(ctx, case, state)
        return advance(ctx, case_id)
    if state.stock_step == "answer" and semantic_out is not None:
        before = _customer_spec_fingerprint(state.spec)
        choice = stock_choice.parse_choice(text)
        apply_result(ctx, state, "extract_spec", semantic_out)
        if before != _customer_spec_fingerprint(state.spec) and choice is None:
            _maybe_warn_budget(ctx, state)
            if _respond_to_message(ctx, state, text, semantic_out):
                state.unclear_streak = 0
            state.pending_fields, state.confirming = [], []
            state.stock_step, state.match_done = None, False
            state.stock_options, state.stock_option_queue = [], []
            state.stock_choice_first, state.defer_to_stock = True, False
            state.last_customer_text = text
            save_state(ctx, case, state)
            return advance(ctx, case_id)
    if stock_choice.handle_reply(state, text, has_image=bool(image_path)):
        state.stock_choice_number_asks = 0
        if state.pick_requested_quantity is not None and state.stock_choice in ("custom", "both"):
            handoff_quantity_request(ctx, state, None, state.pick_requested_quantity)
            save_state(ctx, case, state)
            return advance(ctx, case_id)
        # an answer to the stock-or-custom question: nothing else in it to read
        if state.stock_reask_for:  # not an answer but a question about it: explained once, then asked again
            post_fixed(ctx, state, "help_choice_explain" if state.stock_reask_for == "answer" else "help_pick_again")
            state.stock_reask_for = None
        state.suggestion = None
        save_state(ctx, case, state)
        return advance(ctx, case_id)
    required = [f for f in state.pending_fields if f not in policy.OPTIONAL_FIELDS and f not in ("confirm", "confirm_change")]
    state.last_customer_text = text
    sug = state.suggestion
    suggested_stone_size_pending = bool(sug and "stone_carat" in state.pending_fields)
    sug_words = f"a centre stone of about {sug['carat']} carat" if sug else None
    base = {"text": text, "language": state.language, "existing_spec": state.spec, "image_path": image_path,
            "asked": [f for f in state.pending_fields if f not in ("confirm", "confirm_change")],
            "suggestion": sug_words, "conversation_history": conversation_history,
            "recent_answered_topic": recent_answered_topic,
            "recent_answered_karats": recent_answered_karats}
    out = None
    spec_before = _fingerprint(state.spec)
    previous_karat = state.spec.karat.value if state.spec and state.spec.karat.present else None
    pending_confirmations = [f for f in state.confirming if f in state.pending_fields]
    if semantic_out is not None:
        confirmed = [field for field in pending_confirmations if field in semantic_out.confirmed_fields]
    else:
        confirmed = pending_confirmations if _affirmative_confirmation_is_clear(text) else []
    if confirmed:
        # a plain "yes" to "just to be sure, is it 18K?": confirm exactly what was read back
        out = run_tool(ctx, state, "extract_spec", {**base, "confirm_fields": confirmed}, "policy",
                       "confirmed " + ", ".join(confirmed))
        rest = [f for f in state.pending_fields if f not in confirmed]
        if out is not None and rules.has_more_than_yes(text):
            # "yes, diamond": the yes confirms what was read back; the rest of the message is read as a normal reply
            out2 = run_tool(ctx, state, "extract_spec", {**base, "existing_spec": out.spec, "asked": rest}, "policy",
                            "the rest of a yes-plus-answer reply")
            out = out2 or out
    elif sug and "stone_carat" in required and rules.is_affirmative(text):
        # a plain "yes" to the budget-fitted size we proposed
        out = run_tool(ctx, state, "extract_spec",
                       {**base, "text": f"{sug['carat']} carat", "answering_field": "stone_carat"}, "policy",
                       "accepted the suggested size")
    elif len(required) == 1 and not image_path and not semantic_llm_enabled:
        out = run_tool(ctx, state, "extract_spec", {**base, "answering_field": required[0]}, "policy",
                       f"answer to {required[0]}")
        if out is not None and any("could not parse" in e for e in out.events):
            out = None  # not a direct answer: read it as a free-form reply (the LLM understands it in context)
        elif out is not None and len(text.split()) > 2:
            # Only one field is asked per message, so a customer who answers it AND volunteers more ("18K rose gold, size
            # 7") must not lose the rest: read the whole reply too, on top of the direct answer (which keeps priority).
            out = run_tool(ctx, state, "extract_spec", {**base, "existing_spec": out.spec}, "policy",
                           "details volunteered with the answer") or out
    if out is None and semantic_out is not None:
        out = semantic_out
    if out is None and not state.escalation:
        out = run_tool(ctx, state, "extract_spec", base, "policy", "customer reply")
        if (out is not None and sug and out.accepts_suggestion and "stone_carat" in required
                and not any(s.carat_each for s in (out.spec.stones.value or []) if s.role == "center")):
            out = run_tool(ctx, state, "extract_spec",
                           {**base, "existing_spec": out.spec, "text": f"{sug['carat']} carat",
                            "answering_field": "stone_carat"}, "policy", "the LLM read this as accepting the suggestion")
    if out is not None:
        apply_result(ctx, state, "extract_spec", out)
        current_karat = state.spec.karat.value if state.spec and state.spec.karat.present else None
        if (previous_karat is not None and current_karat is not None
                and previous_karat != current_karat
                and re.search(r"\b(?:actually|sorry|i meant|meant|correction)\b", rules.prepare(text))):
            post_fixed(ctx, state, "karat_correction_noted", kind="status", karat=current_karat)
        semantic_values = semantic_out.multiple_values if semantic_out is not None else None
        _clarify_karat_pair_selection(ctx, state, text, semantic_values)
    keep_suggestion_for_question = bool(
        budget_suggestion_pending and out is not None
        and (out.contains_question or out.message_intent == "question")
    )
    if not keep_suggestion_for_question:
        state.suggestion = None
        if budget_suggestion_pending and not rules.is_affirmative(text):
            state.pending_fields = []
    state.confirming = []
    if (not image_path and not state.budget_adjustment_pending and not state.suggestion
            and _wants_budget_fit(text) and _offer_budget_fit_adjustment(ctx, state, text)):
        save_state(ctx, case, state)
        return advance(ctx, case_id)
    if image_path and state.spec is not None:  # a photo sent mid-conversation: attach it and start its retention clock
        if image_path not in state.spec.reference_images:
            state.spec.reference_images.append(image_path)
        state.image_path = state.image_path or image_path
        acknowledge_photo(ctx, state)
        case.photos_json = [*(case.photos_json or []), {
            "path": image_path,
            "expires_at": (ctx.now() + timedelta(days=ctx.settings.retention_days)).isoformat()}]
    progressed = _fingerprint(state.spec) != spec_before
    if progressed:
        _maybe_warn_budget(ctx, state)
    if state.budget_adjustment_pending and state.suggestion is None and progressed:
        assessment = _budget_assessment(ctx, state)
        if assessment == "within":
            state.budget_adjustment_pending = False
        elif assessment in ("over", "at_risk"):
            state.pending_fields, state.confirming = ["confirm_change"], []
            post_fixed(ctx, state, "budget_adjustment_still_over", kind="question")
            save_state(ctx, case, state)
            return advance(ctx, case_id)
    if out is not None and not rate_answered and _respond_to_message(ctx, state, text, out):
        state.unclear_streak = 0
        if state.budget_adjustment_pending and state.suggestion and "stone_carat" in state.pending_fields:
            _post_budget_fit_adjustment(ctx, state, followup=True)
        else:
            state.pending_fields = _pending_fields_still_unanswered(
                state, state.pending_fields, ctx.settings.ask_below_confidence,
            )
        save_state(ctx, case, state)
        return advance(ctx, case_id)
    if progressed or image_path or confirmed:
        state.unclear_streak = 0
        undecided = state.spec is not None and (state.spec.size_candidates or state.spec.karat_candidates
                                                or state.spec.carat_candidates)
        for field in [] if undecided else required:  # they told us something else: the question is not held against them
            if state.spec is not None and field in state.spec.needs_question(ctx.settings.ask_below_confidence):
                state.ask_attempts[field] = max(0, state.ask_attempts.get(field, 0) - 1)
    elif rate_answered:
        state.unclear_streak = 0
        for field in required:
            state.ask_attempts[field] = max(0, state.ask_attempts.get(field, 0) - 1)
    elif required and text.strip() and _reaffirms_selected_customization(state, text):
        state.unclear_streak, state.help_chips = 0, False
        for field in required:
            state.ask_attempts[field] = max(0, state.ask_attempts.get(field, 0) - 1)
    elif uncertainty_answers_hedged_field or (suggested_stone_size_pending and hedge.message_hedged(text)):
        state.unclear_streak = 0
    elif (required and text.strip() and not guard.is_smalltalk(text) and not state.defer_to_stock and not state.escalation
          and not (state.spec is not None and (state.spec.size_candidates or state.spec.karat_candidates
                                                or state.spec.carat_candidates or state.spec.carat_range))):  # "6 or 7" was understood
        state.unclear_streak += 1  # the message could not be read as an answer to what was asked
        if state.unclear_streak >= guard.UNCLEAR_LIMIT:
            post_fixed(ctx, state, "help_stuck")
            state.escalation = "customer_did_not_answer:" + ",".join(required)  # the same hand-over as asking twice with no usable answer
        else:
            post_fixed(ctx, state, "clarify_question" if ("?" in text or stock_choice.looks_like_a_question(text)) else "help_unclear")
            state.help_chips = True
            for f in required:  # asked again below, without counting this reply as an attempt
                state.ask_attempts[f] = max(0, state.ask_attempts.get(f, 0) - 1)
    if state.budget_adjustment_pending and state.suggestion is None and not state.pending_fields:
        state.pending_fields, state.confirming = ["confirm_change"], []
        post_fixed(ctx, state, "budget_adjustment_what", kind="question")
        save_state(ctx, case, state)
        return advance(ctx, case_id)
    state.pending_fields = []
    save_state(ctx, case, state)
    return advance(ctx, case_id)


def _fingerprint(spec) -> str | None:
    """The spec as the customer would see it change (the version counter ticks on every read, so it is left out)."""
    return spec.model_dump_json(exclude={"version"}) if spec is not None else None


def _customer_spec_fingerprint(spec) -> str | None:
    if spec is None:
        return None
    return spec.model_dump_json(exclude={"version", "style_notes", "overall_confidence"})


def _reaffirms_selected_customization(state: CaseState, text: str) -> bool:
    spec = state.spec
    if not spec or not spec.based_on_sku or not spec.karat.present:
        return False
    return (stock_choice.parse_pick(text, state.stock_options) == spec.based_on_sku
            and rules.extract_karat(text) == spec.karat.value)


def customize_from_piece(ctx: ToolContext, state: CaseState, sku: str, text: str, *, preserve_note: bool = False):
    """The customer picked a stock piece AND asked for a change ("the 2nd one, but make it 22K"). The piece's own details become the
    starting spec, the change is applied on top, and the result is a custom piece (read back to them before it is quoted).
    Returns (spec, changed fields), or (None, []) when the words ask for no change (a plain pick)."""
    from app.pricing.repo import load_price_book
    from app.pricing.types import RowType
    from app.spec.schema import Source, StoneSpec
    rows = load_price_book(ctx.session)
    piece = next((r for r in rows if r.row_type is RowType.STOCK_PIECE and r.sku == sku), None)
    if piece is None or state.spec is None:
        return None, []
    rates = {r.id: r for r in rows if r.row_type is RowType.STONE_RATE}
    base = state.spec.model_copy(deep=True)

    def put(attr, value):
        attr.value, attr.confidence, attr.source, attr.hedged = value, 1.0, Source.STOCK, False
    put(base.piece_type, piece.piece_type)
    put(base.metal, "gold")
    put(base.karat, piece.karat)
    put(base.colour, piece.colour)
    stones = []
    refs = sorted(piece.stones, key=lambda s: (s.carat_each or 0) * s.count, reverse=True)
    for i, ref in enumerate(refs):
        rate = rates.get(ref.stone_rate_id)
        if rate is None:
            continue
        st = StoneSpec(type=rate.stone_type or "unknown", count=ref.count, carat_each=ref.carat_each,
                       quality=rate.stone_quality, role="center" if i == 0 else "side")
        st.stamp(1.0, Source.STOCK.value)
        stones.append(st)
    base.stones.value, base.stones.confidence, base.stones.source = stones or None, 1.0, Source.STOCK
    base.karat_options, base.karat_candidates = [], []
    # the piece's own name ("Rose gold solitaire ring") must not be read as a request for rose gold
    words = text
    for nm in {piece.name_en, piece.name_ar} - {None}:
        words = re.sub(re.escape(nm), " ", words, flags=re.I)
    if preserve_note:
        fixed, changed = base, ["customer_note"]
    else:
        fixed, changed = apply_corrections(base, words)
    if not changed:
        return None, []
    fixed.size_deferred = False
    fixed.based_on_sku, fixed.based_on_name = sku, piece.name_en
    if preserve_note:
        existing = (fixed.style_notes.value or "").strip()
        note = text.strip()
        fixed.style_notes.value = (existing + "; " if existing and note not in existing else "") + note
        fixed.style_notes.value = fixed.style_notes.value[:300]
        fixed.style_notes.confidence = 1.0
        fixed.style_notes.source = Source.CUSTOMER_MODIFICATION
        fixed.style_notes.hedged = False
    return fixed, changed


_CUSTOMIZATION_INTENT = re.compile(
    r"\b(?:custom|customi[sz](?:e|ation)|modify|modification|alter|change|add|remove|replace|adjust)\b|"
    r"تخصيص|تعديل|إضافة|اضافة|تغيير"
)
_SIDE_STONE_REQUEST = re.compile(
    r"\b(?:side|accent)\b.{0,60}\b(?:rub(?:y|ies|ys)|diamonds?|sapphires?|emeralds?|stones?)\b|"
    r"\b(?:rub(?:y|ies|ys)|diamonds?|sapphires?|emeralds?|stones?)\b.{0,60}\b(?:side|accent)\b|"
    r"أحجار.{0,30}(?:جانبية|الياقوت|الماس)"
)
_SIDE_STONE_COUNT = re.compile(
    r"\b(?P<count>\d+|one|two|three|four|five|six|seven|eight|nine|ten)\s+"
    r"(?:(?:small|tiny|little)\s+)?(?:rub(?:y|ies|ys)|diamonds?|sapphires?|emeralds?|stones?)\b",
    re.I,
)
_CUSTOMIZATION_CAPABILITY_QUESTION = re.compile(
    r"\b(?:can|could|would) you (?:customi[sz]e|modify|change) (?:it|this|that)\b|"
    r"\bcan (?:it|this|that) be customi[sz]ed\b|"
    r"هل يمكن(?:ك|كم) (?:تخصيص|تعديل)"
)
_CUSTOMIZATION_ACTION = re.compile(
    r"\b(?:add|remove|replace|change|adjust|make|use|set|put|move|resize|smaller|bigger|larger|"
    r"prongs?|setting|stones?|rub(?:y|ies|ys)|diamonds?|sapphires?|emeralds?|side|accent|engraving)\b|"
    r"أحجار|ياقوت|ألماس|الماس|تغيير|إضافة|اضافة|جانبي"
)


def _is_customization_request(text: str) -> bool:
    return bool(_CUSTOMIZATION_INTENT.search(rules.prepare(text)) or _SIDE_STONE_REQUEST.search(rules.prepare(text)))


def _is_side_stone_request(text: str) -> bool:
    return bool(_SIDE_STONE_REQUEST.search(rules.prepare(text)))


def _side_stone_count(text: str) -> int | None:
    match = _SIDE_STONE_COUNT.search(rules.prepare(text))
    if not match:
        return None
    token = match.group("count").lower()
    return int(token) if token.isdigit() else rules.NUMBER_WORDS.get(token)


def _side_stone_count_is_ambiguous(text: str) -> bool:
    if _side_stone_count(text) is None:
        return False
    prepared = rules.prepare(text)
    if not re.search(r"\b(?:both\s+)?sides?\b", prepared):
        return False
    return not bool(re.search(r"\b(?:each|per|total|altogether|in all)\b", prepared))


def _pick_customization_name(state: CaseState, sku: str) -> str:
    option = next((o for o in state.stock_options if o["sku"] == sku), None)
    name_key = "name_ar" if state.language == "ar" else "name_en"
    return (option.get(name_key) if option else None) or sku


def _ask_pick_customization(ctx: ToolContext, state: CaseState, sku: str, text: str | None = None) -> None:
    if text is not None:
        state.pick_customization_note = text.strip()[:300]
    note = state.pick_customization_note or ""
    state.pick_to_confirm = sku
    state.pick_disambiguation_number = None
    state.pick_disambiguation_asks = 0
    state.pick_confirm_asks = 0
    state.pending_fields, state.confirming = ["pick_confirm"], []
    count = _side_stone_count(note) if _side_stone_count_is_ambiguous(note) else None
    if count is not None:
        post_fixed(ctx, state, "pick_customization_count_clarify", kind="question",
                   piece=_pick_customization_name(state, sku), count=format_number(count, state.language))
    else:
        post_fixed(ctx, state, "pick_change_what", kind="question")


def _has_customization_details(text: str) -> bool:
    return bool(_CUSTOMIZATION_ACTION.search(rules.prepare(text)) or _SIDE_STONE_REQUEST.search(rules.prepare(text)))


def _recover_pick_customization_note(ctx: ToolContext, state: CaseState, current_text: str) -> str | None:
    recent = (ctx.session.query(Inbox).filter_by(case_id=state.case_id)
              .order_by(Inbox.id.desc()).limit(12).all())
    previous = [message.body for message in recent if message.body.strip() != current_text.strip()]
    return (next((body for body in previous if _is_side_stone_request(body)), None)
            or next((body for body in previous if _is_customization_request(body)), None))


def _answers_side_stone_count(text: str) -> bool:
    prepared = rules.prepare(text)
    has_count = bool(re.search(r"\b(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten)\b", prepared))
    has_placement = bool(re.search(r"\b(?:total|all|altogether|each|per|side)\b", prepared))
    return has_count and has_placement


def _handoff_pick_customization(ctx: ToolContext, state: CaseState, sku: str, reply: str) -> None:
    combined = state.pick_customization_note or ""
    if reply:
        combined = f"{combined}; customer clarification: {reply}" if combined else reply
    fixed, changed = customize_from_piece(ctx, state, sku, combined, preserve_note=True)
    if fixed is None:
        raise RuntimeError(f"Could not retain customization request for stock piece {sku}.")
    state.spec = fixed.refresh(ctx.settings.ask_below_confidence, ctx.settings.flag_below_confidence)
    state.stock_choice, state.stock_step = "custom", "done"
    stock_choice.force_custom(state)
    state.chosen_sku = None
    state.pick_to_confirm, state.pick_customization_note = None, None
    state.pick_disambiguation_number = state.pick_requested_quantity = None
    state.pending_fields, state.confirming = [], []
    state.escalation = "customer_customization_requires_jeweller"
    post_fixed(ctx, state, "custom_design_handover", kind="help", piece=_pick_customization_name(state, sku))
    audit(ctx, state, "customization_request_handover", "policy",
          "unpriced stock-piece customization requires jeweller review",
          {"sku": sku, "customer_request": combined},
          {"needs_jeweller": True, "quote_created": False, "changed": changed}, None, 0)


def _handle_pending_pick_customization(ctx: ToolContext, state: CaseState, text: str) -> bool:
    sku = state.pick_to_confirm
    if not sku or not state.pick_customization_note:
        return False
    note = state.pick_customization_note
    count_is_ambiguous = _side_stone_count_is_ambiguous(note)
    if _CUSTOMIZATION_CAPABILITY_QUESTION.search(rules.prepare(text)):
        _ask_pick_customization(ctx, state, sku)
        return True
    if count_is_ambiguous and not _answers_side_stone_count(text):
        _ask_pick_customization(ctx, state, sku)
        return True
    if not _has_customization_details(text) and not (count_is_ambiguous and _answers_side_stone_count(text)):
        _ask_pick_customization(ctx, state, sku)
        return True
    fixed, changed = customize_from_piece(ctx, state, sku, text)
    if fixed is not None and not _is_side_stone_request(note) and not _is_side_stone_request(text):
        state.spec = fixed.refresh(ctx.settings.ask_below_confidence, ctx.settings.flag_below_confidence)
        state.stock_choice, state.stock_step, state.pick_to_confirm = "custom", "done", None
        state.pick_customization_note = None
        state.photo_note_colour = None
        stock_choice.force_custom(state)
        state.details_confirmed, state.confirm_attempts, state.confirming = False, 0, []
        state.ask_attempts = {field: 0 for field in state.ask_attempts}
        state.unclear_streak, state.defer_to_stock, state.escalation = 0, False, None
        audit(ctx, state, "customize_from_piece", "policy",
              f"clarified customization of {sku}: " + ", ".join(changed), None,
              {"sku": sku, "changed": changed}, None, 0)
        return True
    _handoff_pick_customization(ctx, state, sku, text)
    return True


def ask_pick_confirmation(ctx: ToolContext, state: CaseState, sku: str) -> None:
    """Acknowledge the customer's pick, read back its exact price, and ask before sending it for approval."""
    from decimal import Decimal
    from app.messages.speak import speak

    o = next((x for x in state.stock_options if x["sku"] == sku), None)
    if o is None:
        return
    lang = state.language if state.language in T.TEMPLATES else "en"
    name = (o.get("name_ar") if lang == "ar" else o.get("name_en")) or sku
    if o.get("total") is None:  # no price to read back: the jeweller enters today's rate, then the quote follows
        state.chosen_sku, state.stock_choice, state.stock_step = sku, "stock", "done"
        state.pick_to_confirm, state.pick_customization_note = None, None
        state.pending_fields, state.confirming, state.stock_choice_first = [], [], False
        state.escalation, state.rate_checked, state.price_notice_sent = "stock_price_pending", False, True
        state.price_failure = f"No current gold rate for {name} ({sku}); enter today's rate and the quote is prepared."
        post_fixed(ctx, state, "stock_price_pending_pick", kind="help", piece=name)
        state.last_customer_text = None
        return
    colour = T.COLOURS[lang].get(o.get("colour"), o.get("colour") or "")
    composed = speak(ctx, "pick_confirm", lang, purpose="confirm selected stock piece",
                     customer_said=state.last_customer_text, piece=name, karat=o.get("karat") or "",
                     colour=colour, total=Decimal(str(o["total"])))
    ctx.session.add(Outbox(case_id=state.case_id, channel="chat", kind="question", language=state.language,
                           body=composed.text, sent_at=ctx.now()))
    state.pick_to_confirm, state.pending_fields, state.confirming = sku, ["pick_confirm"], []
    state.pick_customization_note = None
    state.last_customer_text = None


def _pick_ordinal(number: int, language: str) -> str:
    words = {
        "en": {1: "first", 2: "second", 3: "third"},
        "ar": {1: "الأول", 2: "الثاني", 3: "الثالث"},
    }
    return words.get(language, words["en"]).get(number, f"number {format_number(number, language)}")


def ask_pick_number_clarification(ctx: ToolContext, state: CaseState, number: int) -> None:
    state.pick_disambiguation_number, state.pick_disambiguation_asks = number, 0
    state.pending_fields = ["pick_disambiguation"]
    ordinal = _pick_ordinal(number, state.language)
    if state.pick_to_confirm:
        option = next((o for o in state.stock_options if o["sku"] == state.pick_to_confirm), None)
        name_key = "name_ar" if state.language == "ar" else "name_en"
        name = (option.get(name_key) if option else None) or state.pick_to_confirm
        post_fixed(ctx, state, "pick_number_clarify_selected", kind="question",
                   number=format_number(number, state.language), ordinal=ordinal, piece=name)
    else:
        post_fixed(ctx, state, "pick_number_clarify", kind="question",
                   number=format_number(number, state.language), ordinal=ordinal)
    state.last_customer_text = None


def handoff_quantity_request(ctx: ToolContext, state: CaseState, sku: str | None, quantity: int) -> None:
    option = next((o for o in state.stock_options if sku and o["sku"] == sku), None)
    lang = state.language if state.language in T.TEMPLATES else "en"
    name_key = "name_ar" if lang == "ar" else "name_en"
    name = (option.get(name_key) if option else None) or (
        T.PIECES[lang].get(state.spec.piece_type.value, "piece") if state.spec and state.spec.piece_type.present else "custom piece")
    if state.spec is not None:
        note = f"Customer requests {quantity} of {name}" + (f" (stock SKU {sku})" if sku else "")
        existing = state.spec.style_notes.value
        state.spec.style_notes.value = (f"{existing}; {note}" if existing else note)[:200]
        state.spec.style_notes.confidence = 1.0
        state.spec.style_notes.source = Source.CUSTOMER_MODIFICATION
        state.spec.style_notes.hedged = False
        state.spec.version += 1
    state.chosen_sku = sku
    state.pick_to_confirm, state.pick_disambiguation_number = None, None
    state.pick_requested_quantity = quantity
    state.stock_choice, state.stock_step = "skipped", "done"
    state.pending_fields, state.confirming = [], []
    state.escalation = "customer_quantity_request"
    post_fixed(ctx, state, "pick_quantity_handover", kind="help", piece=name,
               count=format_number(quantity, lang))
    audit(ctx, state, "quantity_request_handover", "policy", "multiple stock pieces require jeweller pricing",
          {"sku": sku, "quantity": quantity}, {"needs_jeweller": True}, None, 0)


def _ask_multi_order_confirmation(ctx: ToolContext, state: CaseState, count: int, sizes, source_text: str) -> None:
    lang = state.language if state.language in T.TEMPLATES else "en"
    state.pending_multi_order = MultiPieceOrder(count=count, sizes=[str(size) for size in sizes], source_text=source_text)
    state.pending_fields = ["multi_order_confirm"]
    post_fixed(ctx, state, "multi_order_confirm", kind="question",
               count=format_number(count, lang),
               size_a=format_number(sizes[0], lang),
               size_b=format_number(sizes[1], lang))


_SEPARATE_PIECES = re.compile(
    r"\b(?:two|2)\s+(?:separate\s+|different\s+)?(?:pieces|rings|items|bangles|bracelets|necklaces)\b|"
    r"\bseparate\s+(?:pieces|rings|items)\b|قطعتين|قطعتان|منفصل")


def _wants_two_separate_pieces(state: CaseState, text: str) -> bool:
    """The answer to "22K or 24K: one of these, or two separate pieces?" is the second. (Asking to compare both is not this.)"""
    prepared = rules.prepare(text)
    return bool("karat" in state.pending_fields and state.spec is not None and len(state.spec.karat_candidates) == 2
                and _SEPARATE_PIECES.search(prepared) and not re.search(r"\b(?:not|no)\b|\bcompare\b", prepared))


def _handoff_two_karat_pieces(ctx: ToolContext, state: CaseState) -> None:
    """Two pieces are an order the jeweller prices: never turned into a "pick one of these two karats" quote."""
    lang = state.language if state.language in T.TEMPLATES else "en"
    first, second = sorted(state.spec.karat_candidates)
    note = f"Customer wants two separate pieces: one in {first}K and one in {second}K."
    existing = state.spec.style_notes.value
    state.spec.style_notes.value = (f"{existing}; {note}" if existing else note)[-300:]
    state.spec.style_notes.confidence, state.spec.style_notes.hedged = 1.0, False
    state.spec.style_notes.source = Source.CUSTOMER_MODIFICATION
    state.spec.karat = Attr()
    state.spec.karat_candidates, state.spec.karat_options = [], []
    state.spec.version += 1
    state.pending_fields, state.confirming = [], []
    state.pick_requested_quantity = 2
    state.stock_choice, state.stock_step, state.chosen_sku = "skipped", "done", None
    state.escalation = "customer_multi_piece_request"
    post_fixed(ctx, state, "two_karat_pieces_handover", kind="help",
               karat_a=format_number(first, lang), karat_b=format_number(second, lang))
    audit(ctx, state, "multi_piece_request_handover", "policy", "two separate pieces need a jeweller quote",
          {"karats": [first, second]}, {"needs_jeweller": True, "single_piece_quote_created": False}, None, 0)


def _handoff_multi_order(ctx: ToolContext, state: CaseState) -> None:
    order = state.pending_multi_order
    if order is None:
        raise RuntimeError("A confirmed multi-piece request has no stored sizes.")
    lang = state.language if state.language in T.TEMPLATES else "en"
    size_a, size_b = (format_number(Decimal(size), lang) for size in order.sizes)
    if state.spec is not None:
        note = f"Customer requests {order.count} rings in this design: sizes {size_a} and {size_b}."
        existing = state.spec.style_notes.value
        if existing:
            separator = "; "
            keep = max(0, 300 - len(note) - len(separator))
            state.spec.style_notes.value = f"{existing[-keep:] + separator if keep else ''}{note}"[-300:]
        else:
            state.spec.style_notes.value = note
        state.spec.style_notes.confidence = 1.0
        state.spec.style_notes.source = Source.CUSTOMER_MODIFICATION
        state.spec.style_notes.hedged = False
        state.spec.version += 1
    state.pending_fields = []
    state.pending_multi_order = None
    state.pending_quantity_confirmation = state.pending_quantity_confidence = None
    state.pick_requested_quantity = order.count
    state.stock_choice, state.stock_step = "skipped", "done"
    state.chosen_sku = None
    state.escalation = "customer_multi_piece_request"
    post_fixed(ctx, state, "multi_order_handover", kind="help",
               count=format_number(order.count, lang), size_a=size_a, size_b=size_b)
    audit(ctx, state, "multi_piece_request_handover", "policy",
          "multiple ring sizes require a jeweller quote",
          {"count": order.count, "sizes": order.sizes},
          {"needs_jeweller": True, "single_piece_quote_created": False}, None, 0)


_ASKS_ANOTHER = re.compile(r"\b(?:another|different|other|else|back|none|neither)\b|\bchoose again\b|اخرى|أخرى|ثانية|لا شيء")


def handle_pick_confirmation(ctx: ToolContext, state: CaseState, text: str) -> bool:
    """The reply to "Shall I send this piece to the jeweller?". True = handled here."""
    sku = state.pick_to_confirm
    t = rules.prepare(text)
    res = confirm.read_reply(text)
    state.pending_fields = []
    if sku and not state.pick_customization_note and _is_customization_request(text):
        state.pick_customization_note = _recover_pick_customization_note(ctx, state, text)
    if state.pick_customization_note:
        return _handle_pending_pick_customization(ctx, state, text)
    if sku and _is_customization_request(text):
        if _is_side_stone_request(text):
            if _side_stone_count_is_ambiguous(text):
                _ask_pick_customization(ctx, state, sku, text)
            else:
                state.pick_customization_note = text.strip()[:300]
                _handoff_pick_customization(ctx, state, sku, "")
            return True
        fixed, _ = customize_from_piece(ctx, state, sku, text)
        if fixed is None:
            _ask_pick_customization(ctx, state, sku, text)
            return True
    quantity = stock_choice.requested_quantity(text)
    if quantity is not None:
        other = stock_choice.parse_pick(text, state.stock_options)
        target = other if other and other != "custom" else (None if other == "custom" else sku)
        handoff_quantity_request(ctx, state, target, quantity)
        return True
    ambiguous_number = stock_choice.ambiguous_pick_number(text, state.stock_options)
    if ambiguous_number is not None:
        ask_pick_number_clarification(ctx, state, ambiguous_number)
        return True
    fixed, changed = customize_from_piece(ctx, state, sku, text)  # first: "yes but in 22K" is a change, not a plain yes
    if fixed is None and res in ("yes", "flexible", "fixed") and not _ASKS_ANOTHER.search(t):
        state.chosen_sku, state.stock_step, state.pick_to_confirm, state.pick_confirm_asks = sku, "done", None, 0
        state.stock_choice_first = False
        return True
    if fixed is not None:  # "yes but in 22K", "make it 24K": a custom piece made like this one, read back before it is quoted
        state.spec = fixed.refresh(ctx.settings.ask_below_confidence, ctx.settings.flag_below_confidence)
        state.stock_choice, state.stock_step, state.pick_to_confirm = "custom", "done", None
        state.photo_note_colour = None
        stock_choice.force_custom(state)
        state.details_confirmed, state.confirm_attempts, state.confirming = False, 0, []
        state.ask_attempts = {f: 0 for f in state.ask_attempts}
        state.unclear_streak, state.defer_to_stock, state.escalation = 0, False, None
        audit(ctx, state, "customize_from_piece", "policy", f"confirmed {sku} with changes: " + ", ".join(changed), None,
              {"sku": sku, "changed": changed}, None, 0)
        return True
    other = stock_choice.parse_pick(text, state.stock_options)
    if other == "custom":
        state.stock_choice, state.stock_step, state.pick_to_confirm = "custom", "done", None
        stock_choice.force_custom(state)
        return True
    if other and other != sku:  # "no, the 1st one": the other piece is read back instead
        ask_pick_confirmation(ctx, state, other)
        return True
    if res == "change":  # "change something": what? (the answer is read as the changes it is)
        post_fixed(ctx, state, "pick_change_what", kind="question")
        state.pending_fields = ["pick_confirm"]
        return True
    if _ASKS_ANOTHER.search(t) or (res is None and state.pick_confirm_asks >= 1):  # "choose another" / "no": back to the pieces
        state.pick_to_confirm, state.pick_confirm_asks = None, 0
        post_fixed(ctx, state, "help_pick_again", kind="question")
        state.pending_fields = ["stock_pick"]
        return True
    state.pick_confirm_asks += 1  # unclear: asked once more, then back to the pieces
    ask_pick_confirmation(ctx, state, sku)
    return True


def handle_pick_disambiguation(ctx: ToolContext, state: CaseState, text: str) -> bool:
    state.pending_fields = []
    if state.pick_customization_note:
        return _handle_pending_pick_customization(ctx, state, text)
    quantity = stock_choice.requested_quantity(text)
    sku = stock_choice.parse_pick(text, state.stock_options)
    if quantity is not None:
        target = sku if sku and sku != "custom" else (None if sku == "custom" else state.pick_to_confirm)
        state.pick_disambiguation_number = None
        if target or sku == "custom":
            handoff_quantity_request(ctx, state, target, quantity)
        else:
            state.pick_requested_quantity = quantity
            state.pending_fields = ["stock_pick"]
            post_fixed(ctx, state, "pick_quantity_choose_piece", kind="question",
                       count=format_number(quantity, state.language))
        return True
    if stock_choice.ambiguous_pick_number(text, state.stock_options) is not None:
        if state.pick_disambiguation_asks:
            state.pick_disambiguation_number, state.pick_to_confirm = None, None
            state.escalation, state.pending_fields = "customer_unclear_stock_choice", []
            post_fixed(ctx, state, "help_stuck")
        else:
            state.pick_disambiguation_asks += 1
            ask_pick_number_clarification(ctx, state, state.pick_disambiguation_number)
            state.pick_disambiguation_asks = 1
        return True
    if state.pick_requested_quantity is not None and sku:
        state.pick_disambiguation_number = None
        handoff_quantity_request(ctx, state, None if sku == "custom" else sku, state.pick_requested_quantity)
        return True
    if sku == "custom":
        state.pick_disambiguation_number, state.pick_to_confirm = None, None
        if state.pick_requested_quantity is not None:
            handoff_quantity_request(ctx, state, None, state.pick_requested_quantity)
        else:
            state.stock_choice, state.stock_step = "custom", "done"
            stock_choice.force_custom(state)
        return True
    if sku:
        state.pick_disambiguation_number, state.pick_disambiguation_asks = None, 0
        if state.pick_requested_quantity is not None:
            handoff_quantity_request(ctx, state, sku, state.pick_requested_quantity)
        else:
            ask_pick_confirmation(ctx, state, sku)
        return True
    if _ASKS_ANOTHER.search(rules.prepare(text)):
        state.pick_disambiguation_number, state.pick_disambiguation_asks = None, 0
        state.pick_to_confirm = None
        state.pending_fields = ["stock_pick"]
        post_fixed(ctx, state, "help_pick_again", kind="question")
        return True
    if state.pick_to_confirm and re.search(r"\b(?:this|current|same|selected)\b", rules.prepare(text)):
        state.pick_disambiguation_number, state.pick_disambiguation_asks = None, 0
        ask_pick_confirmation(ctx, state, state.pick_to_confirm)
        return True
    if state.pick_disambiguation_asks:
        state.pick_disambiguation_number, state.pick_to_confirm = None, None
        state.escalation, state.pending_fields = "customer_unclear_stock_choice", []
        post_fixed(ctx, state, "help_stuck")
    else:
        state.pick_disambiguation_asks += 1
        ask_pick_number_clarification(ctx, state, state.pick_disambiguation_number)
        state.pick_disambiguation_asks = 1
    return True


_MORE_OPTIONS = re.compile(
    r"\b(?:else|lese|els|other|others|more|different|another|alternatives?|all you (?:got|have)|is that all|"
    r"show (?:me )?all|(?:show|see|browse) (?:me )?(?:the )?(?:collection|collections))\b|"
    r"غير هذا|غيرها|اخرى|أخرى"
)
_ONLY_STONE = re.compile(r"\b(?:only|just|filter)\b|فقط|حصرا|حصرًا")
_NOT_SATISFIED_WITH_STOCK = re.compile(
    r"\b(?:don't|do not|doesn't|does not|didn't|did not)\s+(?:(?:really|likely)\s+)?"
    r"(?:like|love|think|feel|seem|look|work|suit)\b|"
    r"\bnot\s+(?:good|right|great|quite|my style|what i(?:'m| am) looking for)\b|"
    r"\b(?:aren't|are not|isn't|is not)\s+(?:good|right|quite|for me)\b|"
    r"\bnone of (?:these|them)\s+(?:look|seem|feel|is|are)\b|"
    r"لا تعجبني|لا تناسبني|ليست مناسبة|لا تبدو مناسبة"
)


def refine_stock_search(ctx: ToolContext, state: CaseState, text: str) -> bool:
    """Refine the stock search or show the next page when the customer asks for more options."""
    from app.spec.schema import Source, StoneSpec
    if state.spec is None or not state.stock_options:
        return False
    t = rules.prepare(text)
    colour = rules.colour_answer(t)
    current_colour = state.spec.colour.value if state.spec.colour.present else None
    mentioned_colours = rules.colour_mentions(t)
    if (current_colour in mentioned_colours and len(set(mentioned_colours)) > 1
            and mentioned_colours[-1] != current_colour):
        colour = mentioned_colours[-1]
    colour = colour if colour and colour != current_colour else None
    karat = rules.extract_karat(t)
    karat = karat if karat and karat != (state.spec.karat.value if state.spec.karat.present else None) else None
    requested_stone = rules.parse_answer("stone_type", t) if _ONLY_STONE.search(t) else None
    centre = state.spec.centre_stone()
    stone_change = requested_stone if requested_stone and (centre is None or requested_stone != centre.type) else None
    budget = state.spec.budget_aed.value if state.spec.budget_aed.present else None
    same_stone_needs_refresh = bool(
        requested_stone and stone_change is None and budget is not None
        and any(option["total"] is not None and Decimal(option["total"]) > budget
                for option in [*state.stock_options, *state.stock_option_queue])
    )
    if requested_stone and stone_change is None and not same_stone_needs_refresh:
        from app.tools.impl import _STONE_NAMES
        stone_name = _STONE_NAMES[state.language].get(requested_stone, requested_stone)
        post_fixed(ctx, state, "stock_filter_already_applied", kind="question", stone=stone_name)
        state.pending_fields, state.confirming, state.last_customer_text = ["stock_pick"], [], None
        return True
    if colour or karat or stone_change or same_stone_needs_refresh:
        for attr, value in ((state.spec.colour, colour), (state.spec.karat, karat)):
            if value:
                attr.value, attr.confidence, attr.source, attr.hedged = value, 1.0, Source.CUSTOMER_MODIFICATION, False
        if stone_change:
            if centre is None:
                centre = StoneSpec(type=stone_change, role="center")
                state.spec.stones.value = [*(state.spec.stones.value or []), centre]
            centre.type = stone_change
            centre.set_field("type", 1.0, Source.CUSTOMER_MODIFICATION.value)
            state.spec.stones.confidence, state.spec.stones.source = 1.0, Source.CUSTOMER_MODIFICATION
        if colour and not state.spec.metal.present:
            state.spec.metal.value, state.spec.metal.confidence, state.spec.metal.source = "gold", 1.0, Source.CUSTOMER_MODIFICATION
        from app.tools.impl import _STONE_NAMES
        filtered_stone = stone_change or requested_stone
        stone_name = _STONE_NAMES[state.language].get(filtered_stone, filtered_stone) if filtered_stone else None
        words = " ".join(x for x in ((f"{colour} gold" if colour else None), (f"{karat}K" if karat else None),
                                     (f"{stone_name} rings" if stone_name else None)) if x)
        state.spec = state.spec.refresh(ctx.settings.ask_below_confidence, ctx.settings.flag_below_confidence)
        state.photo_note_colour = None  # the photo's guess was just corrected; it is not said again
        state.stock_refined, state.defer_to_stock = words, True
        state.match_done, state.stock_step, state.stock_options, state.stock_choice = False, None, [], None
        state.stock_option_queue = []
        state.top_sku, state.stock_reasks, state.pending_fields, state.confirming = None, 0, [], []
        audit(ctx, state, "refine_stock_search", "policy", f"customer asked for {words} while choosing", None, {"change": words}, None, 0)
        return True
    if _MORE_OPTIONS.search(t):
        if state.stock_option_queue:
            page_size = stock_choice.option_page_size(ctx.settings, browsing=state.defer_to_stock)
            state.stock_options = state.stock_option_queue[:page_size]
            state.stock_option_queue = state.stock_option_queue[page_size:]
            state.stock_step, state.pending_fields, state.confirming = "show", [], []
            state.last_customer_text = text
            return True
        if re.search(r"\b(?:more|else|other|another|different|alternatives?)\b", t):
            post_fixed(ctx, state, "no_more_stock_options", kind="question")
            state.pending_fields, state.confirming = ["stock_pick"], []
            state.last_customer_text = None
            return True
        return False
    if _NOT_SATISFIED_WITH_STOCK.search(t):
        if state.stock_option_queue:
            post_fixed(ctx, state, "stock_not_satisfied_more", kind="question")
            state.pending_fields, state.confirming = ["stock_more_confirmation"], []
        else:
            post_fixed(ctx, state, "stock_not_satisfied_no_more", kind="question")
            state.pending_fields, state.confirming = ["stock_pick"], []
        state.last_customer_text = None
        return True
    return False


def say_what_the_photo_shows(ctx: ToolContext, state: CaseState) -> None:
    """The first reply to a photo says what the analysis saw, so the customer knows it was looked at (the metal colour is said inside
    the next question when it is the colour being confirmed, so it is not said twice)."""
    ph = state.spec.photo if state.spec else None
    if not (ph and ph.available):
        return
    colour = ph.metal_colour if not state.photo_note_colour else None
    stones = ph.visible_stones or 0
    lang = state.language if state.language in T.TEMPLATES else "en"
    names = {"en": {"rose": "rose-gold", "yellow": "yellow-gold", "white": "white or silver-coloured", "two_tone": "two-tone"},
             "ar": {"rose": "ذهبياً وردياً", "yellow": "ذهبياً أصفر", "white": "أبيض أو فضياً", "two_tone": "بلونين"}}[lang]
    metal = names.get(colour) if colour else None
    if metal and stones:
        post(ctx, state, "photo_seen_both", kind="status", metal=metal, count=int(stones))
    elif metal:
        post(ctx, state, "photo_seen_metal", kind="status", metal=metal)
    elif stones:
        post(ctx, state, "photo_seen_stones", kind="status", count=int(stones))


def guard_message(ctx: ToolContext, state: CaseState, kind: str | None, text: str = "") -> None:
    """One short line for an out-of-scope request or a request for a person; the choices appear with it."""
    if kind in ("unsupported", "info") and state.price_failure:  # "any news?": where the request really stands
        post_fixed(ctx, state, "price_pending_again", kind="status")
        state.last_customer_text = None
        return
    if kind == "human":
        post_fixed(ctx, state, "help_human")
        state.escalation = "customer_asked_for_jeweller"
    elif kind == "unsupported":
        post_fixed(ctx, state, "help_unsupported")
        state.help_chips = True
        state.last_customer_text = None  # the next question must not respond to what was asked
    elif kind == "info":
        _answer_direct_question(ctx, state, text)
        state.last_customer_text = None


def _budget_assessment(ctx: ToolContext, state: CaseState) -> str | None:
    """Compare the known spec with a non-persisted pricing-engine result; never returns a customer-facing amount."""
    from decimal import Decimal

    from app.pricing.types import MissingInputError, PricingError
    from app.tools.impl import price_request_to_quote, spec_to_request

    spec = state.spec
    if not spec or not spec.budget_aed.present or (spec.metal.present and spec.metal.value != "gold"):
        return None
    karats = spec.karat_options or ([spec.karat.value] if spec.karat.present else [])
    if not karats:
        return None
    weight = Decimal(state.confirmed_weight_g) if state.confirmed_weight_g else None
    making = Decimal(state.making_override_aed) if state.making_override_aed else None
    quotes = []
    try:
        for karat in karats:
            priced_spec = spec
            if spec.karat_options:
                priced_spec = spec.model_copy(deep=True)
                priced_spec.karat.value = karat
                priced_spec.karat_options = []
            request = spec_to_request(priced_spec, state.chosen_sku, weight, making)
            quote, _ = price_request_to_quote(ctx, request)
            quotes.append(quote)
    except MissingInputError:
        return None
    except PricingError as e:
        audit(ctx, state, "budget_check", "policy", "pricing engine could not compare this spec with the budget",
              {"budget_aed": str(spec.budget_aed.value)}, None, None, 0,
              error=f"{e.__class__.__name__}: {e}"[:500])
        return None
    if not quotes:
        return None
    budget = Decimal(spec.budget_aed.value)
    if min(q.total_low for q in quotes) > budget:
        return "over"
    if max(q.total_high for q in quotes) > budget:
        return "at_risk"
    return "within"


def _maybe_warn_budget(ctx: ToolContext, state: CaseState) -> None:
    if not state.spec or not state.spec.budget_aed.present:
        state.budget_warning_fingerprint = None
        return
    assessment = _budget_assessment(ctx, state)
    floor = _known_stone_floor(ctx, state) if assessment is None else None
    budget = Decimal(state.spec.budget_aed.value)
    warning = (
        "budget_warning" if assessment == "over"
        else "budget_risk" if assessment == "at_risk"
        else "budget_stone_over" if floor is not None and floor > budget
        else "budget_stone_risk" if floor is not None and floor >= budget * Decimal("0.75")
        else None
    )
    # said once for what it is about: a stone-only warning is not repeated because the karat or colour was then chosen
    about = [warning, str(state.spec.budget_aed.value),
             [(s.type, str(s.carat_each), s.count) for s in state.spec.stones.value or []]]
    if warning in ("budget_warning", "budget_risk"):
        about += [state.spec.karat.value, list(state.spec.karat_options)]
    fingerprint = json.dumps(about)
    if warning and fingerprint != state.budget_warning_fingerprint:
        post_fixed(ctx, state, warning)
        state.budget_warning_fingerprint = fingerprint
    elif warning is None:
        state.budget_warning_fingerprint = None


def _known_stone_floor(ctx: ToolContext, state: CaseState) -> Decimal | None:
    """The least the confirmed stones can cost at the shop's rates; None when no stone is confirmed well enough."""
    spec = state.spec
    if (spec is None or not spec.budget_aed.present or spec.budget_aed.hedged
            or not spec.stones.present):
        return None
    from app.pricing.repo import load_price_book
    from app.pricing.types import RowType, StoneUnit

    rates = [
        row for row in load_price_book(ctx.session)
        if row.row_type is RowType.STONE_RATE and row.stone_type
        and row.stone_price_aed is not None and row.stone_unit
        and row.is_current(ctx.now().date())
    ]
    total_floor = Decimal(0)
    counted = False
    for stone in spec.stones.value or []:
        type_prov, carat_prov = stone.p("type"), stone.p("carat")
        if (stone.type in ("", "unknown") or type_prov.confidence < ctx.settings.ask_below_confidence
                or type_prov.hedged or carat_prov.confidence < ctx.settings.ask_below_confidence
                or carat_prov.hedged or stone.carat_each is None):
            continue
        options = [row for row in rates if row.stone_type == stone.type]
        if not options:
            continue
        unit_cost = min(row.stone_price_aed for row in options)
        if options[0].stone_unit is StoneUnit.PER_CARAT:
            total_floor += unit_cost * stone.carat_each * stone.count
        else:
            total_floor += unit_cost * stone.count
        counted = True
    return total_floor if counted else None


def _wants_budget_fit(text: str) -> bool:
    normalized = rules.prepare(text)
    return bool(
        re.search(r"\b(?:adjust|change|modify|redesign|rework|customi[sz]e)\b", normalized)
        and re.search(r"\b(?:design|budget|under|within|fit|afford|spend)\b", normalized)
    )


def _post_budget_fit_adjustment(ctx: ToolContext, state: CaseState, *, followup: bool = False) -> None:
    spec, suggestion = state.spec, state.suggestion
    if not spec or not suggestion or not spec.budget_aed.present:
        return
    amount = T.format_amount(
        spec.budget_aed.value,
        state.language,
        places=0 if spec.budget_aed.value == spec.budget_aed.value.to_integral() else 2,
    )
    budget_text = f"{amount} درهم" if state.language == "ar" else f"AED {amount}"
    post(
        ctx,
        state,
        "budget_fit_adjustment_followup" if followup else "budget_fit_adjustment",
        kind="question",
        budget_text=budget_text,
        suggested_carat=Decimal(suggestion["carat"]),
        suggested_low=Decimal(suggestion["total_low"]),
        suggested_high=Decimal(suggestion["total_high"]),
    )


def _offer_budget_fit_adjustment(ctx: ToolContext, state: CaseState, text: str) -> bool:
    """Offer an engine-priced smaller centre stone only when the customer asks to redesign for their budget."""
    spec = state.spec
    if (not _wants_budget_fit(text) or not spec or not spec.budget_aed.present
            or not spec.karat.present or not spec.piece_type.present or state.chosen_sku
            or (spec.metal.present and spec.metal.value != "gold")
            or _budget_assessment(ctx, state) not in ("over", "at_risk")):
        return False

    centre = spec.centre_stone()
    if not centre or centre.type in ("", "unknown") or centre.carat_each is None:
        return False

    from app.pricing.repo import load_gold_rates, load_price_book
    from app.pricing.suggest import stone_request_for_fit, suggest_centre_carat

    fit_stones = [
        stone.model_copy(update={"carat_each": None}) if stone.role == "center" else stone
        for stone in spec.stones.value or []
    ]
    built = stone_request_for_fit(fit_stones, spec.karat.value, spec.piece_type.value)
    suggestion = None
    if built is not None:
        base, centre_index = built
        max_rate_age = (
            timedelta(hours=ctx.settings.max_rate_age_hours)
            if ctx.settings.max_rate_age_hours is not None else None
        )
        suggestion = suggest_centre_carat(
            base,
            centre_index,
            load_price_book(ctx.session),
            load_gold_rates(ctx.session),
            ctx.now(),
            Decimal(spec.budget_aed.value),
            vat_rate=ctx.settings.vat_rate,
            max_rate_age=max_rate_age,
        )

    state.budget_adjustment_pending = True
    state.details_confirmed = False
    state.confirming = []
    if suggestion is None or suggestion.carat >= centre.carat_each:
        state.suggestion = None
        state.pending_fields = ["confirm_change"]
        post_fixed(ctx, state, "budget_adjustment_no_fit", kind="question")
        return True

    state.suggestion = {
        "carat": str(suggestion.carat),
        "stone_type": suggestion.stone_type,
        "total_low": str(suggestion.quote.total_low),
        "total_high": str(suggestion.quote.total_high),
    }
    state.pending_fields = ["stone_carat"]
    _post_budget_fit_adjustment(ctx, state)
    return True


def _confirmed_summary(ctx: ToolContext, state: CaseState) -> str:
    from app.numcheck.format import format_number

    spec = state.spec
    if spec is None:
        return ""
    threshold = max(0.75, ctx.settings.ask_below_confidence)

    def known(attr):
        return attr.present and attr.confidence >= threshold and not attr.hedged

    parts = []
    if known(spec.karat):
        parts.append(f"{format_number(spec.karat.value, state.language)}K")
    if known(spec.colour):
        colour = T.COLOURS[state.language].get(spec.colour.value, spec.colour.value)
        parts.append(f"{colour} gold")
    if known(spec.piece_type):
        parts.append(T.PIECES[state.language].get(spec.piece_type.value, spec.piece_type.value))
    for stone in spec.stones.value or []:
        if stone.type in ("", "unknown") or stone.p("type").confidence < threshold or stone.p("type").hedged:
            continue
        from app.tools.impl import _STONE_NAMES
        stone_name = _STONE_NAMES[state.language].get(stone.type, stone.type)
        if stone.shape:
            shape = {
                "en": {"round": "round", "oval": "oval", "princess": "princess-cut", "pear": "pear-shaped"},
                "ar": {"round": "دائري", "oval": "بيضاوي", "princess": "بقطع أميرة", "pear": "كمثري"},
            }.get(state.language, {}).get(stone.shape, stone.shape)
            stone_name = f"{shape} {stone_name}"
        if stone.carat_each is not None and stone.p("carat").confidence >= threshold and not stone.p("carat").hedged:
            stone_name = f"{format_number(stone.carat_each, state.language)} carat {stone_name}"
        if stone.role == "center":
            parts.append(stone_name)
        elif stone.count_known and stone.p("count").confidence >= threshold and not stone.p("count").hedged:
            parts.append(f"{format_number(stone.count, state.language)} side {stone_name}")
    if known(spec.size):
        size = format_number(spec.size.value.number, state.language)
        if spec.size.value.kind == "ring_size_ae":
            parts.append(f"ring size {size}")
        elif spec.size.value.kind == "bangle_in":
            parts.append(f"bangle size {size} inches")
        elif spec.size.value.kind == "length_cm":
            parts.append(f"length {size} cm")
        elif spec.size.value.kind == "diameter_mm":
            parts.append(f"diameter {size} mm")
        else:
            parts.append(f"size {size}")
    if spec.based_on_name:
        parts.append(f"based on {spec.based_on_name}")
    if known(spec.budget_aed):
        amount = T.format_amount(spec.budget_aed.value, state.language,
                                 places=0 if spec.budget_aed.value == spec.budget_aed.value.to_integral() else 2)
        parts.append(("ميزانية " if state.language == "ar" else "budget AED ") + amount)
    return ", ".join(parts)


def _piece_label(state: CaseState) -> str:
    spec = state.spec
    lang = state.language if state.language in T.PIECES else "en"
    piece_type = spec.piece_type.value if spec and spec.piece_type.present else "piece"
    return T.PIECES[lang].get(piece_type, T.PIECES[lang]["other"])


_STATUS_ASKED = re.compile(r"\b(?:any (?:news|updates?)|news yet|ready yet|status|how long|still waiting)\b|جديد|وش صار|ايش صار")


def _post_response(ctx: ToolContext, state: CaseState, template: str, text: str, **slots) -> None:
    status_asked = template in ("details_answer", "details_not_ready") and _STATUS_ASKED.search(rules.prepare(text))
    if state.price_failure and (status_asked or (template == "question_unknown" and not state.pending_fields)):
        template, slots = "price_pending_again", {}
    from app.messages.speak import speak

    composed = speak(ctx, template, state.language, purpose="answer the customer's message using only known details",
                     customer_said=text, **slots)
    ctx.session.add(Outbox(case_id=state.case_id, channel="chat", kind="status", language=state.language,
                           body=composed.text, sent_at=ctx.now()))


def _pending_karat_preference(text: str) -> int | None:
    normalized = rules.prepare(text)
    for clause in re.split(r"\b(?:but|however|although)\b", normalized, maxsplit=1):
        if re.search(r"\b(?:prefer|like|want|choose|select|go with)\b", clause):
            karat = rules.parse_answer("karat", clause)
            if karat in KARATS:
                return karat
    return None


def _has_gold_rate_cue(text: str) -> bool:
    return bool(re.search(
        r"\b(?:rate|rates|price|prices|cost|costs|today|market|value|values|per\s+gram|"
        r"gram\s+(?:figure|price|rate|value)|standing|how much)\b|"
        r"سعر|اسعار|الغرام|للجرام|للغرام|كم",
        rules.prepare(text),
    ))


def _karat_rate_request(text: str, *, awaiting_karat: bool = False) -> list[int] | None:
    normalized = rules.prepare(text)
    rate_words = re.search(
        r"\b(?:rate|rates|price|prices|priced|pricing|cost|costs|today'?s?|per gram|market|value|values|"
        r"standing|figure|how much|gram)\b|سعر|اسعار|الغرام|للجرام|للغرام|كم",
        normalized,
    )
    comparison = re.search(
        r"\b(?:compare|comparison|difference|different|vs|versus)\b|الفرق|مقارنة|قارن",
        normalized,
    )
    explicit_rate = re.search(
        r"\brate(?:s)?\b|\btoday'?s?\b|\bper\s+gram\b|\bmarket\s+(?:rate|price|cost|value)\b|"
        r"\bgold\s+(?:today|now)\b|سعر\s+الذهب|سعر\s+الغرام|سعر\s+الجرام",
        normalized,
    )
    gold_rate = re.search(
        r"\bgold\s+(?:rate|rates|price|prices|cost|costs)\b|"
        r"\b(?:rate|rates|price|prices|cost|costs)\s+(?:of|for)\s+gold\b|"
        r"\bper\s+gram\b|\bgold\s+(?:today|now)\b|سعر\s+الذهب|اسعار\s+الذهب|سعر\s+الغرام|سعر\s+الجرام",
        normalized,
    )

    all_karats = re.search(
        r"\b(?:each|every|all)\s+(?:of\s+the\s+)?(?:gold\s+)?karats?\b|"
        r"\b(?:each|every|all)\s+karat\s+(?:rate|price|cost)s?\b|"
        r"\b(?:rates?|prices?|costs?)\s+(?:for|of|per)\s+(?:(?:each|every|all)\s+)?(?:gold\s+)?karats?\b|"
        r"\b(?:per|for\s+each)\s+(?:gold\s+)?karat\b|"
        r"كل\s+(?:عيار|العيارات)|جميع\s+العيارات|لكل\s+عيار",
        normalized,
    )
    if (awaiting_karat or explicit_rate) and rate_words and re.search(
        r"\b(?:rates?|prices?|costs?)\b.{0,30}\b(?:all|every)\b", normalized,
    ):
        all_karats = True
    karat_options = "|".join(str(karat) for karat in KARATS)
    karat_values = sorted({
        int(value)
        for match in re.finditer(
            rf"(?<!\d)({karat_options})\s*(?:k|karat)\b|(?:عيار)\s*({karat_options})", normalized
        )
        for value in match.groups() if value
    })
    product_question = re.search(
        r"\b(?:ring|bracelet|bangle|necklace|chain|earring|jewellery|jewelry|piece)\b|"
        r"خاتم|سوار|اساور|قلادة|سلسلة|قطعة",
        normalized,
    )
    if rate_words and not product_question and re.search(r"عيار\s*\d{1,2}", normalized):
        mentioned_karats = {
            int(value) for value in re.findall(r"(?<!\d)(9|14|18|21|22|24)(?!\d)", normalized)
        }
        if len(mentioned_karats) > 1:
            karat_values = sorted(mentioned_karats)
    shared_suffix_pair = re.search(
        rf"(?<!\d)({karat_options})(?!\d)\s*(?:and|or|&|\+|,|/)\s*"
        rf"({karat_options})\s*(?:k|karat)\b",
        normalized,
    )
    if shared_suffix_pair:
        karat_values = sorted({
            *karat_values,
            int(shared_suffix_pair.group(1)),
            int(shared_suffix_pair.group(2)),
        })
    if ((awaiting_karat and rate_words) or comparison or explicit_rate or gold_rate) and not karat_values:
        karat_values = sorted({
            int(value) for value in re.findall(r"(?<!\d)(9|14|18|21|22|24)(?!\d)", normalized)
        })
    # A product-price question such as "what does this ring cost?" is not a request for the raw gold rate.
    if (awaiting_karat or explicit_rate) and comparison and re.search(
        r"\b(?:all|every)\b|كل|جميع", normalized,
    ) and not product_question:
        return list(KARATS)
    if len(karat_values) >= 2 and comparison and (not product_question or explicit_rate):
        return karat_values
    if not rate_words:
        return None
    if awaiting_karat and re.search(r"\b(?:all|every|compare|comparison)\b|مقارنة|قارن", normalized) \
            and not product_question:
        return list(KARATS)
    contextual_each = (
        awaiting_karat
        and not karat_values
        and not product_question
        and bool(re.search(
            r"\b(?:for|of)\s+(?:each|every|all)\b|لكل(?:\s+واحد)?|كل\s+واحد",
            normalized,
        ))
    )
    if contextual_each:
        all_karats = True
    if product_question and not all_karats and not explicit_rate:
        return None
    specific_karat_rate = bool(
        karat_values and (not product_question or explicit_rate)
        and (len(karat_values) == 1 or explicit_rate or comparison or awaiting_karat
             or (len(karat_values) > 1 and rate_words and not product_question))
    )
    if not all_karats and not gold_rate and not specific_karat_rate:
        return None
    if all_karats or (gold_rate and not karat_values):
        return list(KARATS)
    if karat_values:
        return karat_values
    return list(KARATS)


def _rate_request_for_turn(state: CaseState, text: str, previous_topic: str | None,
                           previous_karats: list[int], semantic_out: BaseModel | None) -> list[int] | None:
    if semantic_out is not None:
        rate_cue = _has_gold_rate_cue(text)
        contextual_followup = bool(re.search(
            r"\b(?:what about|how about|then|and|difference|compare)\b|سعر|الفرق|مقارنة|قارن",
            rules.prepare(text),
        ))
        rate_context = previous_topic == "gold_rates" and (rate_cue or contextual_followup)
        if (getattr(semantic_out, "question_topic", None) in ("price", "gold_rates")
                and "confirm" in state.pending_fields
                and state.spec is not None and state.spec.karat.value in KARATS
                and _affirmative_confirmation_is_clear(text)
                and rate_cue):
            return [state.spec.karat.value]
        if getattr(semantic_out, "requested_all_karats", False):
            return list(KARATS) if rate_cue or rate_context else None
        if getattr(semantic_out, "question_topic", None) == "gold_rates":
            if not rate_cue and not rate_context:
                return None
            requested = getattr(semantic_out, "requested_karats", [])
            if not requested and previous_topic == "gold_rates" and previous_karats:
                return list(dict.fromkeys(previous_karats))
            return list(dict.fromkeys(requested or list(KARATS)))
        if getattr(semantic_out, "question_topic", None) == "price":
            requested = _karat_rate_request(
                text, awaiting_karat=("karat" in state.pending_fields or previous_topic == "gold_rates"),
            )
            if requested is not None:
                return requested
            product_question = re.search(
                r"\b(?:ring|bracelet|bangle|necklace|chain|earring|jewellery|jewelry|piece)\b|"
                r"خاتم|سوار|اساور|قلادة|سلسلة|قطعة",
                rules.prepare(text),
            )
            explicit_rate = re.search(
                r"\b(?:rate|rates|per\s+gram|market\s+(?:rate|price|cost))\b|سعر\s+الذهب|"
                r"سعر\s+الغرام|سعر\s+الجرام",
                rules.prepare(text),
            )
            if product_question and not explicit_rate:
                return None
        if (getattr(semantic_out, "question_topic", None) == "price"
                and "karat" in state.confirming
                and "karat" in getattr(semantic_out, "confirmed_fields", [])
                and state.spec is not None and state.spec.karat.value in KARATS):
            return [state.spec.karat.value]
        requested = getattr(semantic_out, "requested_karats", [])
        if requested and (rate_cue or rate_context):
            return list(dict.fromkeys(requested))
        return None

    if _is_multi_karat_product_quote_request(state, text):
        return None
    normalized = rules.prepare(text)
    if ((("karat" in state.confirming) or ("confirm" in state.pending_fields))
            and state.spec and state.spec.karat.value in KARATS
            and _affirmative_confirmation_is_clear(text)
            and not rules.extract_karats(text)
            and re.search(r"\b(?:rate|rates|price|prices|cost|costs|how much)\b|سعر|اسعار|كم", normalized)
            and not re.search(
                r"\b(?:ring|bracelet|bangle|necklace|chain|earring|jewellery|jewelry|piece)\b|"
                r"خاتم|سوار|اساور|قلادة|سلسلة|قطعة",
                normalized,
            )):
        return [state.spec.karat.value]
    has_gold_spec = bool(
        state.spec and (
            state.spec.metal.value == "gold" or state.spec.karat.present
            or state.spec.karat_candidates or state.spec.karat_options
        )
    )
    all_rates = re.search(
        r"\b(?:rates?|prices?|costs?)\b.{0,30}\b(?:all|every)\b|"
        r"\b(?:compare|comparison)\b.{0,20}\ball\b|كل\s+(?:عيار|العيارات)|جميع\s+العيارات",
        normalized,
    )
    product_or_stock = re.search(
        r"\b(?:stock|pieces?|designs?|rings?|bracelets?|bangles?|necklaces?|chains?|earrings?)\b|"
        r"المخزون|قطع|خواتم|أساور|عقود",
        normalized,
    )
    if has_gold_spec and all_rates and not product_or_stock:
        return list(KARATS)

    requested = _karat_rate_request(
        text, awaiting_karat="karat" in state.pending_fields or previous_topic == "gold_rates",
    )
    if requested is not None:
        return requested

    if previous_topic == "gold_rates":
        mentioned = rules.extract_karats(text)
        followup = re.search(
            r"\b(?:then|what about|how about|and|difference|compare|rate|rates|price|prices|cost|costs)\b|"
            r"سعر|الفرق|مقارنة",
            rules.prepare(text),
        )
        if mentioned and followup and not _explicit_karat_choice(text, mentioned):
            return list(dict.fromkeys(mentioned))
        if (not mentioned and previous_karats
                and re.search(r"\b(?:rate|rates|price|prices|cost|costs|how much)\b|سعر|كم", rules.prepare(text))):
            return list(previous_karats)

    return None


def _confirm_yes_pending_fields(ctx: ToolContext, state: CaseState, text: str,
                                semantic_fields: list[str] | None = None) -> bool:
    pending = [field for field in state.confirming if field in state.pending_fields]
    if semantic_fields is None:
        hedged_agreement = rules.is_affirmative(text) and hedge.message_hedged(text)
        confirmed = pending if _affirmative_confirmation_is_clear(text) or hedged_agreement else []
    else:
        confirmed = [field for field in pending if field in semantic_fields]
    if not confirmed:
        return False
    out = run_tool(
        ctx, state, "extract_spec",
        {"text": "yes", "language": state.language, "existing_spec": state.spec, "confirm_fields": confirmed},
        "policy", "confirmed " + ", ".join(confirmed),
    )
    if out is None:
        return False
    apply_result(ctx, state, "extract_spec", out)
    tentative = hedge.has_explicit_hedge_marker(text, soft=False) or (text.rstrip().endswith(("?", "؟")) and len(text.split()) <= 3)
    if tentative:
        for field in confirmed:
            if field in ("stone_carat", "stone_type", "side_stone_carat", "side_stone_type"):
                stone = None
                if state.spec is not None:
                    stone = state.spec.side_target(field) if field.startswith("side_") else state.spec.centre_stone()
                if stone is not None:
                    stone.set_field(
                        field="carat" if field.endswith("carat") else "type",
                        confidence=HEDGE_CAP,
                        source=Source.CUSTOMER_ANSWER.value,
                        hedged=True,
                    )
                    state.spec.sync_stones()
            elif state.spec is not None and hasattr(state.spec, field):
                attr = getattr(state.spec, field)
                attr.confidence = min(attr.confidence, HEDGE_CAP)
                attr.hedged = True
    state.pending_fields = [field for field in state.pending_fields if field not in confirmed]
    state.confirming = [field for field in state.confirming if field not in confirmed]
    return True


def _is_multi_karat_product_quote_request(state: CaseState, text: str) -> bool:
    has_candidates = bool(
        state.spec and (state.spec.karat_candidates or state.spec.karat_options)
    )
    asks_for_prices = bool(re.search(
        r"\b(?:price|prices|cost|costs|quote|quotes)\b|سعر|اسعار",
        rules.prepare(text),
    ))
    asks_for_market_rates = bool(re.search(
        r"\b(?:rate|rates|today'?s|market|per gram|difference|compare|comparison)\b|"
        r"سعر\s+الذهب|الغرام|للجرام|للغرام|الفرق|مقارنة",
        rules.prepare(text),
    ))
    return has_candidates and rules.wants_both(text) and asks_for_prices and not asks_for_market_rates


def _affirmative_confirmation_is_clear(text: str) -> bool:
    normalized = rules.prepare(text)
    if re.search(r"(?:^|[،,؛;\s])(نعم|ايوه|اي|صحيح|تمام|موافق)(?:[،,؛;\s]|$)", normalized):
        return True
    if confirm.read_reply(text) != "yes":
        return False
    for clause, hedged in hedge.clause_flags(text):
        if hedged and hedge.message_hedged(clause.rstrip(" ?؟")):
            return False
    return True


def _explicit_karat_choice(text: str, requested_karats: list[int]) -> bool:
    normalized = rules.prepare(text)
    if re.search(r"\b(?:rate|rates|price|prices|cost|costs|per gram)\b|سعر|اسعار|الغرام|للجرام|للغرام", normalized):
        return False
    selected = rules.extract_karat(normalized)
    if selected not in requested_karats:
        return False
    return bool(re.search(
        r"\b(?:i want|i choose|choose|select|go with|make it|switch to|change to|"
        r"i'd like|please make|yes,?\s*(?:18|21|22|24|14|9)\s*k?)\b|"
        r"اريد|أريد|اختار|اختر|اجعله|اجعلي|نعم",
        normalized,
    ) or re.fullmatch(r"\s*(?:9|14|18|21|22|24)\s*k?\s*", normalized))


def _answer_karat_rates(ctx: ToolContext, state: CaseState, requested_karats: list[int],
                        *, repeated: bool = False) -> bool:
    from app.tools.impl import GoldRateIn, get_gold_rate, latest_rates
    from app.numcheck.check import check_text

    rate_result = get_gold_rate(ctx, GoldRateIn(karat=requested_karats[0] if len(requested_karats) == 1 else None))
    rates = {rate.karat: rate for rate in rate_result.rates if rate.karat in requested_karats}
    if not rates:
        joiner = " and " if state.language != "ar" else " و"
        karats_text = joiner.join(f"{format_number(karat, state.language)}K" for karat in requested_karats)
        body = T.render(
            "gold_rates_repeat_unavailable" if repeated else "gold_rates_unavailable",
            state.language, karats_text=karats_text,
        )
        expected = [Decimal(karat) for karat in requested_karats]
        check = check_text(body, expected, required=expected)
        ctx.session.add(NumberCheckLog(ts=ctx.now(), target="message", target_ref=state.case_id, ok=check.ok,
                                       mismatches_json=check.mismatches, missing_json=check.missing, excerpt=body[:500]))
        if check.ok:
            ctx.session.add(Outbox(case_id=state.case_id, channel="chat", kind="status", language=state.language,
                                   body=body, sent_at=ctx.now()))
            state.last_answered_topic = "gold_rates"
            state.last_answered_karats = list(requested_karats)
        else:
            state.escalation = "customer_gold_rate_number_check_blocked"
        return True

    rows_by_id = {row.id: row for row in latest_rates(ctx, None if len(requested_karats) > 1 else requested_karats[0])}
    all_demo = all(
        row_id in rows_by_id and (
            "sample" in (rows_by_id[row_id].note or "").lower()
            or "demo" in (rows_by_id[row_id].note or "").lower()
            or rows_by_id[row_id].source.lower() in {"demo", "seed"}
            or (rows_by_id[row_id].entered_by or "").lower() == "seed"
        )
        for row_id in (rate.id for rate in rates.values())
    )
    labels = []
    expected_numbers: list[Decimal] = []
    for karat in requested_karats:
        rate = rates.get(karat)
        if rate is None:
            continue
        amount = T.format_amount(rate.rate_aed_per_g, state.language, places=2)
        label = f"{format_number(karat, state.language)}K: AED {amount}"
        row = rows_by_id.get(rate.id)
        is_demo = bool(row and (
            "sample" in (row.note or "").lower()
            or "demo" in (row.note or "").lower()
            or row.source.lower() in {"demo", "seed"}
            or (row.entered_by or "").lower() == "seed"
        ))
        if is_demo:
            if not all_demo:
                label += " (demo sample)"
        elif rate.stale:
            label += " (stale)"
        labels.append(label)
        expected_numbers.extend((Decimal(karat), rate.rate_aed_per_g))

    missing_karats = [karat for karat in requested_karats if karat not in rates]
    for karat in missing_karats:
        formatted_karat = format_number(karat, state.language)
        labels.append(
            f"{formatted_karat}K: no recorded rate available"
            if state.language != "ar"
            else f"{formatted_karat}K: لا يوجد سعر مسجل"
        )
        expected_numbers.append(Decimal(karat))

    if len(requested_karats) == 2 and all(karat in rates for karat in requested_karats):
        difference = abs(rates[requested_karats[0]].rate_aed_per_g - rates[requested_karats[1]].rate_aed_per_g)
        labels.append(f"Difference: AED {T.format_amount(difference, state.language, places=2)}")
        expected_numbers.append(difference)

    template = "gold_rates_repeat" if repeated else "gold_rates_demo" if all_demo else (
        "gold_rates_stale" if any(rate.stale for rate in rates.values()) else "gold_rates_current"
    )
    body = T.render(template, state.language, rates_text="\n".join(f"- {label}" for label in labels))
    check = check_text(body, expected_numbers, required=expected_numbers)
    ctx.session.add(NumberCheckLog(ts=ctx.now(), target="message", target_ref=state.case_id, ok=check.ok,
                                   mismatches_json=check.mismatches, missing_json=check.missing, excerpt=body[:500]))
    if check.ok:
        ctx.session.add(Outbox(case_id=state.case_id, channel="chat", kind="status", language=state.language,
                               body=body, sent_at=ctx.now()))
        state.last_answered_topic = "gold_rates"
        state.last_answered_karats = list(requested_karats)
    else:
        state.escalation = "customer_gold_rate_number_check_blocked"
    return True


def _answer_direct_question(ctx: ToolContext, state: CaseState, text: str) -> None:
    normalized = rules.prepare(text)
    if re.search(r"\b(?:how long|how soon|when|timeline|timeframe)\b|متى|كم يستغرق", normalized):
        _post_response(ctx, state, "process_answer", text)
        return
    if state.sent:
        _post_response(ctx, state, "price_answer_shared", text)
        return
    question_key = _question_key(text)
    if state.last_unanswered_question == question_key:
        if state.repeated_unanswered_question:
            state.escalation = "repeated_unanswered_price_question"
            post_fixed(ctx, state, "help_stuck")
            return
        state.repeated_unanswered_question = True
        _post_response(ctx, state, "price_answer_clarify", text)
        return
    state.last_unanswered_question = question_key
    state.repeated_unanswered_question = False
    if not state.spec or not state.spec.budget_aed.present:
        _post_response(ctx, state, "price_answer_pending", text)
        return
    assessment = _budget_assessment(ctx, state)
    template = {"over": "price_answer_over", "at_risk": "price_answer_risk",
                "within": "price_answer_within"}.get(assessment, "price_answer_unavailable")
    _post_response(ctx, state, template, text)


def _question_key(text: str) -> str:
    return re.sub(r"\s+", " ", rules.prepare(text)).strip(" .?!")


def _pending_fields_still_unanswered(state: CaseState, fields: list[str], ask_below: float) -> list[str]:
    remaining = []
    for field in fields:
        if field in ("confirm", "confirm_change", *stock_choice.STOCK_FIELDS):
            remaining.append(field)
        elif field == "budget_range":
            if state.budget_range_candidates:
                remaining.append(field)
        elif field == "stone_carat" and state.suggestion is not None:
            remaining.append(field)
        elif field in policy.OPTIONAL_FIELDS:
            if state.spec is None or not getattr(state.spec, field).present:
                remaining.append(field)
        elif state.spec is None or field in state.spec.needs_question(ask_below):
            remaining.append(field)
    return remaining


def _is_uncertainty_reply_for_hedged_field(state: CaseState, text: str) -> bool:
    if state.spec is None or not hedge.message_hedged(text):
        return False
    for field in state.pending_fields:
        if field in ("karat", "colour", "size") and getattr(state.spec, field).hedged:
            return True
        if field == "stone_carat":
            centre = state.spec.centre_stone()
            carat_provenance = centre.prov.get("carat") if centre is not None else None
            if carat_provenance is not None and carat_provenance.hedged:
                return True
    return False


def _respond_to_message(ctx: ToolContext, state: CaseState, text: str, out: BaseModel) -> bool:
    if (not str(getattr(out, "method", "")).startswith("llm")
            and _is_multi_karat_product_quote_request(state, text)):
        return False
    normalized = rules.prepare(text)
    if re.search(r"\bsapphire\b|sapphire|سفير|صفير", normalized) and re.search(r"\binstead\b|بدلا|بدل", normalized):
        if state.spec is not None:
            centre = state.spec.centre_stone()
            if centre is None:
                centre = StoneSpec(type="sapphire", role="center")
                state.spec.stones.value = [centre, *(state.spec.stones.value or [])]
            else:
                centre.type = "sapphire"
                centre.set_field("type", CONF_ANSWER, Source.CUSTOMER_ANSWER.value)
            state.spec.version += 1
            state.spec.sync_stones()
        _post_response(ctx, state, "stone_substitution_answer", text, stone="sapphire")
        return True
    if _is_context_recap_request(text):
        _post_response(ctx, state, "context_recap", text)
        return True
    if (_is_ring_size_fit_question(text) and state.spec is not None
            and state.spec.size.present and state.spec.size.value.kind == "ring_size_ae"):
        size = format_number(state.spec.size.value.number, state.language)
        _post_response(ctx, state, "ring_size_fit_answer", text, size=size)
        return True
    if _is_other_colour_question(text):
        _post_response(ctx, state, "colour_options_answer", text)
        return True
    if _is_platinum_availability_question(text):
        _post_response(ctx, state, "platinum_availability", text)
        return True
    if re.search(r"\b(?:open on|opening hours|business hours|closed on)\b", rules.prepare(text)):
        _post_response(ctx, state, "question_unknown", text)
        return True
    if re.search(r"\bengrave|engraving\b", rules.prepare(text)):
        _post_response(ctx, state, "engraving_unknown", text)
        return True
    if (re.search(r"\b(?:smaller|less|cheaper)\b", rules.prepare(text))
            and state.spec is not None and state.spec.centre_stone() is not None
            and state.spec.centre_stone().carat_each is not None):
        carat = format_number(state.spec.centre_stone().carat_each, state.language)
        _post_response(ctx, state, "carat_comparison_offer", text, carat=carat)
        return True
    centre = state.spec.centre_stone() if state.spec is not None else None
    if (re.search(r"\bsapphires?\b", rules.prepare(text)) and "instead" in rules.prepare(text)
            and centre is not None and centre.type == "sapphire"):
        _post_response(ctx, state, "stone_substitution_answer", text, stone="sapphire")
        return True
    intent = out.message_intent
    rate_cue = _has_gold_rate_cue(text)
    if (not rate_cue and hedge.has_explicit_hedge_marker(text)
            and any(getattr(out.spec, field).present for field in ("piece_type", "karat", "colour", "size", "stones"))):
        return False
    if out.contains_question or intent == "question":
        topic = out.question_topic
        asks_karat_rates = out.requested_all_karats or bool(out.requested_karats)
        if (topic == "gold_rates" or asks_karat_rates) and rate_cue:
            requested = list(out.requested_karats)
            if out.requested_all_karats or not requested:
                requested = list(KARATS)
            _answer_karat_rates(ctx, state, requested)
        elif topic == "price":
            _answer_direct_question(ctx, state, text)
        elif topic == "process":
            template = (
                "ordering_process_answer"
                if re.search(r"\b(?:ordering process|how .* order|how does .* process|how do i get .* made)\b",
                             rules.prepare(text))
                else "process_answer"
            )
            _post_response(ctx, state, template, text)
        elif topic == "details":
            summary = _confirmed_summary(ctx, state)
            _post_response(ctx, state, "details_answer" if summary else "details_not_ready", text,
                           **({"summary": summary} if summary else {}))
        elif topic == "options":
            template = "question_unknown" if re.search(r"\bengrave|engraving\b", rules.prepare(text)) else "options_answer"
            _post_response(ctx, state, template, text)
        else:
            _post_response(ctx, state, "question_unknown", text)
        return True
    if intent == "reaction":
        template = "reaction_negative" if out.message_sentiment == "negative" else "reaction_positive"
        _post_response(ctx, state, template, text)
        return True
    if intent == "unrelated":
        _post_response(ctx, state, "help_unrelated", text)
        state.last_customer_text = None
        return True
    return False


def _reask(state: CaseState) -> None:
    for f in state.pending_fields:
        if f not in policy.OPTIONAL_FIELDS:
            state.ask_attempts[f] = max(0, state.ask_attempts.get(f, 0) - 1)
    state.pending_fields, state.confirming = [], []


def note_stock_first(ctx: ToolContext, state: CaseState, semantic_intent, text: str) -> None:
    if (ctx.settings.stock_choice_enabled and state.stock_step is None and not state.quote_id and state.spec is not None
            and _explicit_stock_custom_choice_request(text)):
        state.stock_choice_first = True  # open to either: ask which, do not pick for them
        return
    browse = bool(semantic_intent and semantic_intent.stock_browse) or stock_choice.is_collection_browse_request(text)
    custom = bool(semantic_intent.custom_build) if semantic_intent else _is_explicit_custom_made_request(text)
    if (not browse or not ctx.settings.stock_choice_enabled or state.stock_step is not None
            or state.quote_id or state.spec is None or state.spec.karat_options):
        return
    if custom:
        state.stock_choice_first = True
    else:
        state.defer_to_stock = True


def _prepare_stock_custom_choice_request(ctx: ToolContext, state: CaseState, text: str) -> bool:
    if (not ctx.settings.stock_choice_enabled or state.quote_id or state.bundle_stage
            or state.sent or state.approval_requested or state.spec is None):
        return False
    state.pending_fields, state.confirming = [], []
    state.pick_to_confirm = None
    state.pick_disambiguation_number = None
    state.pick_disambiguation_asks = 0
    state.pick_requested_quantity = None
    state.pick_customization_note = None
    state.pick_confirm_asks = 0
    state.stock_choice = None
    state.stock_step = None
    state.match_done = False
    state.stock_options, state.stock_option_queue = [], []
    state.defer_to_stock = False
    state.stock_choice_first = True
    state.last_customer_text = text
    return True


def note_stock_choice_first(ctx: ToolContext, state: CaseState, semantic_intent) -> None:
    if (not ctx.settings.stock_choice_enabled or state.spec is None
            or not state.spec.piece_type.present
            or not state.spec.needs_question(ctx.settings.ask_below_confidence)
            or state.spec.karat_options or state.spec.karat_candidates or state.spec.size_candidates
            or state.spec.carat_candidates or semantic_intent is None or ctx.llm is None):
        return
    if _is_explicit_custom_made_request(state.last_customer_text or ""):
        if _explicit_stock_custom_choice_request(state.last_customer_text or ""):
            state.stock_choice_first = True
        return
    if (state.language == "ar" and state.spec.piece_type.value == "ring"
            and not state.spec.size.present):
        return
    if (semantic_intent.stock_browse
            or semantic_intent.multiple_values
            or semantic_intent.message_intent in ("reaction", "unrelated")):
        return
    if semantic_intent.custom_build:
        started = time.monotonic()
        history = recent_conversation(ctx.session, state.case_id)
        result, events = classify_stock_custom_choice(
            state.last_customer_text or "", ctx.llm, ctx.settings, state.spec, history,
        )
        audit(
            ctx, state, "classify_stock_custom_choice", "llm",
            "resolved the initial stock/custom choice when extraction suggested a custom path",
            {"customer_message": state.last_customer_text,
             "conversation_history": history},
            {"choice": result, "events": events}, None, (time.monotonic() - started) * 1000,
            error="; ".join(events) if result is None and events else None,
        )
        if result == "custom":
            return
        if result == "stock":
            state.defer_to_stock = True
            return
    state.stock_choice_first = True


def _clarify_karat_pair_selection(ctx: ToolContext, state: CaseState, text: str,
                                  multiple_values: list[RawMultipleValues] | None = None) -> bool:
    if multiple_values is not None:
        karat_values = next(
            (entry for entry in multiple_values if entry.field == "karat" and len(entry.values) >= 2),
            None,
        )
        if karat_values is None:
            return False
        try:
            pair = list(dict.fromkeys(int(value) for value in karat_values.values))
        except (TypeError, ValueError):
            pair = list(dict.fromkeys(rules.extract_karats(text)))
        if len(pair) < 2 or any(value not in KARATS for value in pair) or state.spec is None:
            return False
        state.spec.karat_candidates = pair
        state.spec.karat_options = []
        if state.spec.karat.present:
            state.spec.karat.confidence = min(
                state.spec.karat.confidence, max(0.0, ctx.settings.ask_below_confidence - 0.01),
            )
            state.spec.karat.hedged = True
        state.spec.version += 1
        state.pending_fields, state.confirming = [], []  # asked afresh, offering exactly these karats
        state.ask_attempts["karat"] = max(0, state.ask_attempts.get("karat", 0) - 1)
        return True

    prepared = rules.prepare(text)
    pair = rules.extract_karat_pair(prepared)
    if not pair and re.search(r"\b(?:either|between)\b", prepared):
        pair = rules.extract_karat_alternatives(prepared, bare=True)
    if len(pair) != 2 or state.spec is None:
        return False
    explicit_two_pieces = re.search(
        r"\b(?:two|a pair of|pair of)\b.{0,60}\b(?:rings?|bracelets?|bangles?|necklaces?|chains?|earrings?|pieces?)\b|"
        r"\b(?:one|first)\b.{0,40}\b(?:other|another|second)\b",
        rules.prepare(text),
    )
    explicit_multi_quote = re.search(r"\b(?:both|each|compare|comparison)\b", rules.prepare(text)) or re.search(
        r"\b(?:in|at)\s+(?:9|14|18|21|22|24)\s*k?\s*(?:and|or|&|\+|,|/)\s*"
        r"(?:9|14|18|21|22|24)\s*k?\b",
        rules.prepare(text),
    )
    state.spec.karat_candidates = list(pair)
    if explicit_two_pieces or explicit_multi_quote:
        state.spec.karat_options = list(pair)
        return False

    state.spec.karat_options = []
    if state.spec.karat.present:
        state.spec.karat.confidence = min(
            state.spec.karat.confidence, max(0.0, ctx.settings.ask_below_confidence - 0.01),
        )
        state.spec.karat.hedged = True
    state.spec.version += 1
    return True


def _handle_multiple_values(ctx: ToolContext, state: CaseState, text: str,
                            multiple_values: list[RawMultipleValues]) -> str | None:
    for entry in multiple_values:
        if len(entry.values) < 2:
            continue
        if entry.field == "karat":
            state.spec = state.spec or Spec()
            if _clarify_karat_pair_selection(ctx, state, text, [entry]):
                return "advance"
            post_fixed(ctx, state, "multiple_values_clarify", kind="question", field="gold karat")
            state.pending_fields, state.confirming = ["karat"], []
            state.waiting = "customer"
            return "wait"
        if entry.field in ("budget", "budget_aed"):
            budget_range = rules.extract_budget_range(rules.prepare(text))
            if budget_range is not None:
                _record_budget_range(state, budget_range)
                return "advance"
        approximate_range = rules.extract_approximate_carat_range(text)
        if (entry.field == "stone_carat" and state.spec is not None
                and approximate_range is not None and state.spec.carat_range == list(approximate_range)):
            continue
        if entry.field == "size":
            if sizing.equivalent_us_eu_ring_size(text) is not None:
                continue
            separate_items = re.search(
                r"\b(?:for the pair|pair of|my partner|matching rings|two rings|one for|its mate|another|the other|"
                r"separate pieces|we need)\b",
                rules.prepare(text),
            )
            if separate_items and len(entry.values) == 2:
                try:
                    sizes = [Decimal(value) for value in entry.values]
                except (InvalidOperation, TypeError, ValueError):
                    sizes = []
                if sizes and all(size.is_finite() and size > 0 for size in sizes):
                    _ask_multi_order_confirmation(ctx, state, 2, sizes, text)
                    return "advance"
            if state.spec is not None:
                state.spec.size.value = None
                state.spec.size.confidence = 0.0
                state.spec.size.source = None
                state.spec.size.hedged = False
            post_fixed(ctx, state, "multiple_size_clarify", kind="question")
            state.pending_fields, state.confirming = ["size"], []
            state.waiting = "customer"
            return "wait"
        field_labels = {
            "stone_carat": ("centre-stone size", "حجم الحجر الرئيسي"),
            "side_stone_carat": ("side-stone size", "حجم الأحجار الجانبية"),
            "budget_aed": ("budget", "الميزانية"),
        }
        en_label, ar_label = field_labels.get(entry.field, (entry.field.replace("_", " "), entry.field))
        post_fixed(ctx, state, "multiple_values_clarify", kind="question",
                   field=ar_label if state.language == "ar" else en_label)
        state.pending_fields, state.confirming = [entry.field], []
        state.waiting = "customer"
        return "wait"
    return None


def _apply_browse_context(ctx: ToolContext, state: CaseState, text: str, semantic_out) -> None:
    before = _fingerprint(state.spec)
    apply_result(ctx, state, "extract_spec", semantic_out)
    _confirm_yes_pending_fields(ctx, state, text, semantic_out.confirmed_fields)
    if _fingerprint(state.spec) != before:
        _maybe_warn_budget(ctx, state)


def _reset_for_browse(state: CaseState) -> None:
    state.pending_fields, state.confirming = [], []
    state.pick_to_confirm = None
    state.pick_disambiguation_number = None
    state.pick_disambiguation_asks = 0
    state.pick_requested_quantity = None
    state.pick_customization_note = None
    state.pick_confirm_asks = 0
    state.stock_choice = "stock"
    state.defer_to_stock = True
    state.stock_choice_first = False


def _post_no_stock_reason(ctx: ToolContext, state: CaseState, out) -> None:
    """Why no card is shown, as specifically as the code knows it."""
    spec, lang = state.spec, state.language if state.language in T.TEMPLATES else "en"
    candidates = out.match.candidates if out is not None else []

    def has(candidate, attribute: str) -> bool:
        return any(e.attribute == attribute and e.status not in ("contradiction", "missing_data")
                   for e in candidate.explanations)

    piece = spec.piece_type.value if spec and spec.piece_type.present else None
    of_type = [c for c in candidates if piece is None or has(c, "piece_type")]
    if piece and not of_type:
        post_fixed(ctx, state, "stock_browse_none_of_type", kind="help", piece=T.PIECES[lang].get(piece, piece))
        return
    if spec and spec.budget_aed.present and out is not None:
        unbounded = spec.model_copy(deep=True)
        unbounded.budget_aed.value = None
        if stock_choice.offerable(out, ctx.settings, allow_below_threshold=True, browsing=True, spec=unbounded):
            post_fixed(ctx, state, "stock_none_under_budget", kind="help")
            return
    centre = spec.centre_stone() if spec else None
    if centre is not None and centre.type not in ("", "unknown") and not any(has(c, "stone_type") for c in of_type):
        post_fixed(ctx, state, "stock_browse_none_stone", kind="help",
                   piece=T.PIECES[lang].get(piece or "other"),
                   stone=_STONE_LABELS[lang].get(centre.type, centre.type))
        return
    post_fixed(ctx, state, "stock_browse_no_results", kind="help")


def _show_options(ctx: ToolContext, state: CaseState) -> None:
    shown = run_tool(ctx, state, "show_stock_options", stock_choice.build_args("show_stock_options", state),
                     "policy", "show the pieces the customer asked to see")
    if shown is not None:
        stock_choice.apply(state, "show_stock_options", shown)
        mismatches = _stock_browse_mismatches(state)
        if mismatches:
            post_fixed(ctx, state, "stock_browse_mismatch", kind="status", mismatch=" and ".join(mismatches))


def _handle_stock_browse_request(ctx: ToolContext, case: Case, state: CaseState, text: str) -> CaseState:
    """A request to see pieces always ends in real cards, or in the specific reason there are none. It is read-only with respect
    to the order: pending questions, a missing gold rate, or a quote already open never turn it into silence or a promise."""
    state.last_customer_text = text
    if not ctx.settings.stock_choice_enabled:
        post_fixed(ctx, state, "stock_browse_unavailable", kind="help")
        audit(ctx, state, "stock_browse_unavailable", "policy", "stock browsing is switched off for this shop",
              {"customer_message": text}, {"stock_choice_enabled": False}, None, 0)
        save_state(ctx, case, state)
        return state
    if state.spec is None:
        state.spec = Spec(language=state.language)

    current_quote = ctx.session.get(QuoteRow, state.quote_id) if state.quote_id else None
    switchable = bool(current_quote and current_quote.kind == "range" and not state.bundle_stage and not state.sent
                      and current_quote.status in ("draft", "pending_approval")
                      and current_quote.request_json and not current_quote.request_json.get("sku"))
    locked = bool(not switchable and (state.bundle_stage or state.sent or state.quote_id or state.approval_requested))
    if switchable or locked:
        out = run_tool(ctx, state, "match_inventory", {"spec": state.spec}, "policy",
                       "show stock pieces without changing the open quote")
        options = stock_choice.offerable(out, ctx.settings, allow_below_threshold=True, browsing=True,
                                         spec=state.spec, message=text) if out is not None else []
        options = options[:stock_choice.option_page_size(ctx.settings, browsing=True)]
        if not options:
            _post_no_stock_reason(ctx, state, out)
        elif switchable:
            state.stock_options, state.stock_option_queue = options, []
            stock_choice._describe_options(ctx, state)
            _show_options(ctx, state)
            state.waiting = "customer"
        else:
            previous = state.stock_options
            state.stock_options = options
            stock_choice._describe_options(ctx, state)
            state.reference_options = [dict(o) for o in state.stock_options]
            state.stock_offer_sets.append([dict(o) for o in state.stock_options])
            state.stock_options = previous
            lang = state.language if state.language in T.TEMPLATES else "en"
            ctx.session.add(Outbox(case_id=state.case_id, channel="chat", kind="stock_options", language=state.language,
                                   body=T.render("stock_browse_readonly", lang), sent_at=ctx.now()))
        save_state(ctx, case, state)
        return state

    # at a page of pieces, "more" / "another colour" refines it; naming the collection on a narrow page opens the whole browse
    already_browsing = bool(state.stock_step == "pick_answer" and state.stock_options and (
        state.defer_to_stock
        or not re.search(r"collection|catalog|designs|مجموع|تصاميم", rules.prepare(text))))
    _reset_for_browse(state)
    if already_browsing and refine_stock_search(ctx, state, text):
        if state.match_done:  # the next page, or a message saying there is nothing further
            save_state(ctx, case, state)
            return advance(ctx, state.case_id)
        _reset_for_browse(state)  # the colour / karat / stone changed: search again below
    state.stock_step, state.match_done = None, False
    state.stock_options, state.stock_option_queue = [], []
    before = reply.last_outbox_id(ctx, state.case_id)
    out = run_tool(ctx, state, "match_inventory", {"spec": state.spec}, "policy", "the customer asked to see pieces")
    if out is not None:
        apply_result(ctx, state, "match_inventory", out)
    if state.stock_options:
        _show_options(ctx, state)
    else:
        if not reply.new_messages(ctx, state.case_id, before) and not state.escalation:
            _post_no_stock_reason(ctx, state, out)
        state.stock_step, state.stock_choice, state.defer_to_stock = "done", None, False
        state.match_done = False
    save_state(ctx, case, state)
    return advance(ctx, state.case_id)


def _recheck_stock_browse_intent(ctx: ToolContext, state: CaseState, text: str,
                                 conversation_history: list[dict[str, str]], semantic_out) -> None:
    if (ctx.llm is None or not ctx.settings.stock_choice_enabled or state.spec is None
            or state.quote_id or state.bundle_stage or state.sent or state.approval_requested):
        return
    if not state.pending_fields and state.stock_step != "pick_answer":
        return

    started = time.monotonic()
    result, events = classify_stock_browse_intent(
        text, ctx.llm, ctx.settings, state.spec, state.pending_fields, conversation_history,
    )
    audit(
        ctx, state, "classify_stock_browse_intent", "llm",
        "rechecked an independent browse request while a field or stock selection was pending",
        {"customer_message": text, "pending_fields": state.pending_fields,
         "conversation_history": conversation_history},
        {"stock_browse": result, "events": events}, None, (time.monotonic() - started) * 1000,
        error="; ".join(events) if result is None and events else None,
    )
    if result is True:
        semantic_out.stock_browse = True


def resume(ctx: ToolContext, case_id: str) -> CaseState:
    """Continue after a jeweller action (approve/reject/edit) or a data fix (gold rate entered)."""
    case, state = load_state(ctx, case_id)
    if state.escalation and state.escalation.startswith(("tool_error", "no_legal", "step_limit")):
        pass  # stays escalated until a person clears it
    else:
        state.escalation = None
    if state.price_failure:  # the jeweller may have fixed the rate or the price book
        state.price_failure, state.rate_checked = None, False
    save_state(ctx, case, state)
    return advance(ctx, case_id)
