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
from datetime import timedelta

from pydantic import BaseModel

from app.db.models import AuditLog, Case, Inbox, Outbox, QuoteRow
from app.llm.base import LLMProvider, LLMProviderError
from app.messages import templates as T
from app.spec import hedge, rules
from app.spec.extract import apply_corrections
from app.spec.schema import Source
from app.tools.core import REGISTRY, ToolContext, next_id

from . import confirm, guard, policy, stock_choice
from .policy import FINISH, WAIT_CUSTOMER, WAIT_JEWELLER
from .state import CaseState

PLANNER_SYSTEM = (
    "You plan the next step of a jewellery custom-order agent. You are given the case state and a list of "
    "legal next moves. Choose exactly one of the legal moves. Reply with ONLY JSON: "
    '{"tool": "<one of legal_next_moves>", "reason": "<short reason, no numbers>"}. '
    "Never include prices, weights or any other numbers."
)

_ARABIC = re.compile(r"[؀-ۿ]")


def detect_language(text: str, default: str = "en") -> str:
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return default
    return "ar" if sum(1 for c in letters if _ARABIC.match(c)) / len(letters) > 0.4 else "en"


# ------------------------------------------------------------------ persistence helpers
def load_state(ctx: ToolContext, case_id: str) -> tuple[Case, CaseState]:
    case = ctx.session.get(Case, case_id)
    if case is None:
        raise KeyError(f"Unknown case {case_id}")
    return case, CaseState.model_validate(case.state_json)


def save_state(ctx: ToolContext, case: Case, state: CaseState) -> None:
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


def post_fixed(ctx: ToolContext, state: CaseState, template: str, kind: str = "help", **slots) -> None:
    """A message about what the assistant can NOT do, sent word for word from the template: never through the wording model, which once
    answered 'do you deliver to Abu Dhabi?' with 'We do deliver to Abu Dhabi' (a promise nobody made)."""
    lang = state.language if state.language in T.TEMPLATES else "en"
    ctx.session.add(Outbox(case_id=state.case_id, channel="chat", kind=kind, language=state.language, body=T.render(template, lang, **slots),
                           sent_at=ctx.now()))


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
        state.spec = out.spec
        state.spec.language = state.language  # the spec carries the case's language, never a stale default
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
    while not state.finished and state.steps < ctx.settings.planner_max_steps:
        stock_choice.refresh_bundle(ctx, state)
        refresh_quote_status(ctx, state)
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
            state.finished = True
            state.outcome = "rejected" if state.quote_status == "rejected" else "completed"
            audit(ctx, state, FINISH, by, reason, None, {"outcome": state.outcome}, None, 0)
            break
        out = run_tool(ctx, state, choice, policy.build_args(choice, state), by, reason)
        if out is None:
            continue  # escalation was set; next iteration waits for the jeweller
        apply_result(ctx, state, choice, out)
        stock_choice.after_tool(state, choice)
    else:
        if not state.finished:
            state.escalation = state.escalation or "step_limit"
            state.waiting = "jeweller"
    save_state(ctx, case, state)
    return state


def _wait(ctx: ToolContext, state: CaseState, which: str, by: str, reason: str | None) -> None:
    state.waiting = "customer" if which == WAIT_CUSTOMER else "jeweller"
    audit(ctx, state, which, by, reason, None, {"waiting_for": state.waiting, "escalation": state.escalation},
          None, 0)


# ------------------------------------------------------------------ entry points
def start_case(ctx: ToolContext, text: str, *, language: str | None = None, image_path: str | None = None,
               customer_id: str | None = None) -> CaseState:
    now = ctx.now()
    # the words the customer wrote beat the UI toggle (the page sends its default 'en' with an Arabic message)
    lang = detect_language(text, language or "en")
    case_id = next_id(ctx.session, Case, "C", now)
    state = CaseState(case_id=case_id, language=lang, image_path=image_path, last_customer_text=text)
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
        if image_path:
            acknowledge_photo(ctx, state)
        note_stock_first(ctx, state, text, [])
        if not image_path:
            guard_message(ctx, state, guard.classify(text))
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
        first.body = f"{greeting(case_id, language, with_photo)} {first.body}"
        ctx.session.flush()


def customer_reply(ctx: ToolContext, case_id: str, text: str, *, image_path: str | None = None) -> CaseState:
    case, state = load_state(ctx, case_id)
    ctx.session.add(Inbox(case_id=case_id, body=text, image_path=image_path, language=state.language, ts=ctx.now()))
    if detect_language(text, state.language) == "ar":
        state.language = "ar"
    state.last_customer_text = text
    state.help_chips = False
    if state.escalation and str(state.escalation).startswith("customer_") and not state.quote_id and text.strip():
        post_fixed(ctx, state, "handover_wait")  # already with the jeweller: say so instead of staying silent
        state.help_chips = False
        save_state(ctx, case, state)
        return advance(ctx, case_id)
    advised = next((f for f in state.pending_fields if f in ("karat", "colour")), None)
    if (advised and state.spec is not None and state.spec.is_missing(advised) and not image_path and len(text.split()) <= 10 and rules.wants_detail_later(rules.prepare(text)) and not re.search(r"size|مقاس|budget|ميزاني|price|سعر", rules.prepare(text))
            and not rules.extract_karat(rules.prepare(text)) and rules.parse_answer("colour", text) is None):
        # "idk" to the karat or the colour: a short piece of advice and the same choices, not "sorry, I didn't catch that". A second
        # "idk" is handed to the jeweller, who advises in person.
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
    kind = None if image_path else guard.classify(text)
    if kind:  # they asked for something we do not do, or for a person: say so briefly and give them choices
        guard_message(ctx, state, kind)
        if kind == "human":
            state.confirming, state.pending_fields = [], []
        elif state.pending_fields and state.stock_step not in ("answer", "pick_answer"):
            _reask(state)  # the open question is asked again after the message (it is not counted against the customer)
            state.last_customer_text = None  # ...and does not respond to it: the wording model must not answer what we cannot
        save_state(ctx, case, state)
        return advance(ctx, case_id)
    if state.pick_to_confirm and state.stock_step == "pick_answer" and not image_path:
        if handle_pick_confirmation(ctx, state, text):
            save_state(ctx, case, state)
            return advance(ctx, case_id)
    if state.stock_step == "pick_answer" and state.stock_options and not image_path:
        sku = stock_choice.parse_pick(text, state.stock_options)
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
    if "confirm" in state.pending_fields and not image_path:  # the read-back before the quote
        res = confirm.read_reply(text)
        if res in (None, "change"):
            fixed, changed = apply_corrections(state.spec, text)  # "no, make it 22K" is a correction, not just a "no"
            if changed:
                state.spec = fixed.refresh(ctx.settings.ask_below_confidence, ctx.settings.flag_below_confidence)
                state.details_confirmed, state.pending_fields, state.confirming, state.unclear_streak = False, [], [], 0
                audit(ctx, state, "apply_corrections", "policy", "customer corrected: " + ", ".join(changed), None, {"changed": changed}, None, 0)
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
            save_state(ctx, case, state)
            return advance(ctx, case_id)
        if res == "change":
            post(ctx, state, "readback_change", kind="question")
            state.pending_fields, state.confirming = ["confirm_change"], []
            save_state(ctx, case, state)
            return advance(ctx, case_id)
    if ("confirm" in state.pending_fields or "confirm_change" in state.pending_fields) and not image_path:
        fixed, changed = apply_corrections(state.spec, text)  # "no, make it 22K": an explicit correction replaces what was there
        if changed:
            state.spec = fixed.refresh(ctx.settings.ask_below_confidence, ctx.settings.flag_below_confidence)
            state.details_confirmed, state.pending_fields, state.confirming, state.unclear_streak = False, [], [], 0
            audit(ctx, state, "apply_corrections", "policy", "customer corrected: " + ", ".join(changed), None, {"changed": changed}, None, 0)
            save_state(ctx, case, state)
            return advance(ctx, case_id)
        # otherwise the reply is read as usual below; the details are read back again afterwards
    if stock_choice.handle_reply(state, text, has_image=bool(image_path)):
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
    sug_words = f"a centre stone of about {sug['carat']} carat" if sug else None
    base = {"text": text, "language": state.language, "existing_spec": state.spec, "image_path": image_path,
            "asked": [f for f in state.pending_fields if f not in ("confirm", "confirm_change")], "suggestion": sug_words}
    out = None
    spec_before = _fingerprint(state.spec)
    confirmed = [f for f in state.confirming if f in state.pending_fields]
    if confirmed and rules.is_affirmative(text) and not hedge.message_hedged(text):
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
    elif len(required) == 1 and not image_path:
        out = run_tool(ctx, state, "extract_spec", {**base, "answering_field": required[0]}, "policy",
                       f"answer to {required[0]}")
        if out is not None and any("could not parse" in e for e in out.events):
            out = None  # not a direct answer: read it as a free-form reply (the LLM understands it in context)
        elif out is not None and len(text.split()) > 2:
            # Only one field is asked per message, so a customer who answers it AND volunteers more ("18K rose gold, size
            # 7") must not lose the rest: read the whole reply too, on top of the direct answer (which keeps priority).
            out = run_tool(ctx, state, "extract_spec", {**base, "existing_spec": out.spec}, "policy",
                           "details volunteered with the answer") or out
    if out is None and not state.escalation:
        out = run_tool(ctx, state, "extract_spec", base, "policy", "customer reply")
        if (out is not None and sug and out.accepts_suggestion and "stone_carat" in required
                and not any(s.carat_each for s in (out.spec.stones.value or []) if s.role == "center")):
            out = run_tool(ctx, state, "extract_spec",
                           {**base, "existing_spec": out.spec, "text": f"{sug['carat']} carat",
                            "answering_field": "stone_carat"}, "policy", "the LLM read this as accepting the suggestion")
    if out is not None:
        apply_result(ctx, state, "extract_spec", out)
    state.suggestion = None
    state.confirming = []
    if image_path and state.spec is not None:  # a photo sent mid-conversation: attach it and start its retention clock
        if image_path not in state.spec.reference_images:
            state.spec.reference_images.append(image_path)
        state.image_path = state.image_path or image_path
        acknowledge_photo(ctx, state)
        case.photos_json = [*(case.photos_json or []), {
            "path": image_path,
            "expires_at": (ctx.now() + timedelta(days=ctx.settings.retention_days)).isoformat()}]
    note_stock_first(ctx, state, text, required)
    progressed = _fingerprint(state.spec) != spec_before
    if progressed or image_path or confirmed:
        state.unclear_streak = 0
    elif (required and text.strip() and not guard.is_smalltalk(text) and not state.defer_to_stock and not state.escalation
          and not (state.spec is not None and (state.spec.size_candidates or state.spec.karat_candidates
                                                or state.spec.carat_candidates))):  # "6 or 7" was understood
        state.unclear_streak += 1  # the message could not be read as an answer to what was asked
        if state.unclear_streak >= guard.UNCLEAR_LIMIT:
            post_fixed(ctx, state, "help_stuck")
            state.escalation = "customer_did_not_answer:" + ",".join(required)  # the same hand-over as asking twice with no usable answer
        else:
            post_fixed(ctx, state, "help_question" if ("?" in text or stock_choice.looks_like_a_question(text)) else "help_unclear")
            state.help_chips = True
            for f in required:  # asked again below, without counting this reply as an attempt
                state.ask_attempts[f] = max(0, state.ask_attempts.get(f, 0) - 1)
    state.pending_fields = []
    save_state(ctx, case, state)
    return advance(ctx, case_id)


def _fingerprint(spec) -> str | None:
    """The spec as the customer would see it change (the version counter ticks on every read, so it is left out)."""
    return spec.model_dump_json(exclude={"version"}) if spec is not None else None


def customize_from_piece(ctx: ToolContext, state: CaseState, sku: str, text: str):
    """The customer picked a stock piece AND asked for a change ("the 2nd one, but make it 22K"). The piece's own details become the
    starting spec, the change is applied on top, and the result is a custom piece (read back to them before it is quoted).
    Returns (spec, changed fields), or (None, []) when the words ask for no change (a plain pick)."""
    from app.pricing.repo import load_price_book
    from app.pricing.types import RowType
    from app.spec.schema import Attr, Source, StoneSpec
    rows = load_price_book(ctx.session)
    piece = next((r for r in rows if r.row_type is RowType.STOCK_PIECE and r.sku == sku), None)
    if piece is None or state.spec is None:
        return None, []
    rates = {r.id: r for r in rows if r.row_type is RowType.STONE_RATE}
    base = state.spec.model_copy(deep=True)

    def put(attr, value):
        attr.value, attr.confidence, attr.source, attr.hedged = value, 1.0, Source.CUSTOMER_ANSWER, False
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
        st = StoneSpec(type=rate.stone_type or "unknown", count=ref.count if i else 1, carat_each=ref.carat_each,
                       quality=rate.stone_quality, role="center" if i == 0 else "side")
        st.stamp(1.0, Source.CUSTOMER_ANSWER.value)
        stones.append(st)
    base.stones.value, base.stones.confidence, base.stones.source = stones or None, 1.0, Source.CUSTOMER_ANSWER
    base.karat_options, base.karat_candidates = [], []
    # the piece's own name ("Rose gold solitaire ring") must not be read as a request for rose gold
    words = text
    for nm in {piece.name_en, piece.name_ar} - {None}:
        words = re.sub(re.escape(nm), " ", words, flags=re.I)
    fixed, changed = apply_corrections(base, words)
    if not changed:
        return None, []
    fixed.based_on_sku, fixed.based_on_name = sku, piece.name_en
    return fixed, changed


def ask_pick_confirmation(ctx: ToolContext, state: CaseState, sku: str) -> None:
    """Read the chosen stock piece back (name, karat, colour, exact price) and ask whether to send it to the jeweller."""
    from decimal import Decimal
    o = next((x for x in state.stock_options if x["sku"] == sku), None)
    if o is None:
        return
    lang = state.language if state.language in T.TEMPLATES else "en"
    name = (o.get("name_ar") if lang == "ar" else o.get("name_en")) or sku
    colour = T.COLOURS[lang].get(o.get("colour"), o.get("colour") or "")
    post_fixed(ctx, state, "pick_confirm", kind="question", piece=name, karat=o.get("karat") or "", colour=colour,
               price=f"{Decimal(str(o['total'])):,.2f}")
    state.pick_to_confirm, state.pending_fields, state.confirming = sku, ["pick_confirm"], []
    state.last_customer_text = None


_ASKS_ANOTHER = re.compile(r"\b(?:another|different|other|else|back|none|neither)\b|\bchoose again\b|اخرى|أخرى|ثانية|لا شيء")


def handle_pick_confirmation(ctx: ToolContext, state: CaseState, text: str) -> bool:
    """The reply to "Shall I send this piece to the jeweller?". True = handled here."""
    sku = state.pick_to_confirm
    t = rules.prepare(text)
    res = confirm.read_reply(text)
    state.pending_fields = []
    fixed, changed = customize_from_piece(ctx, state, sku, text)  # first: "yes but in 22K" is a change, not a plain yes
    if fixed is None and res in ("yes", "flexible", "fixed") and not _ASKS_ANOTHER.search(t):
        state.chosen_sku, state.stock_step, state.pick_to_confirm, state.pick_confirm_asks = sku, "done", None, 0
        return True
    if fixed is not None:  # "yes but in 22K", "make it 24K": a custom piece made like this one, read back before it is quoted
        state.spec = fixed.refresh(ctx.settings.ask_below_confidence, ctx.settings.flag_below_confidence)
        state.stock_choice, state.stock_step, state.pick_to_confirm = "custom", "done", None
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


_MORE_OPTIONS = re.compile(r"\b(?:else|lese|els|other|others|more|different|another|alternatives?)\b|غير هذا|غيرها|اخرى|أخرى")


def refine_stock_search(ctx: ToolContext, state: CaseState, text: str) -> bool:
    """While the customer is choosing a stock piece: "you have anything like yellow gold?" changes the request (their words beat the photo's
    guess) and the stock is searched again; "anything else?" is answered honestly (these are the closest) with the way on. True = handled."""
    from app.spec.schema import Source
    if state.spec is None or not state.stock_options:
        return False
    t = rules.prepare(text)
    colour = rules.colour_answer(t)
    colour = colour if colour and colour != (state.spec.colour.value if state.spec.colour.present else None) else None
    karat = rules.extract_karat(t)
    karat = karat if karat and karat != (state.spec.karat.value if state.spec.karat.present else None) else None
    if colour or karat:
        for attr, value in ((state.spec.colour, colour), (state.spec.karat, karat)):
            if value:
                attr.value, attr.confidence, attr.source, attr.hedged = value, 1.0, Source.CUSTOMER_MODIFICATION, False
        if colour and not state.spec.metal.present:
            state.spec.metal.value, state.spec.metal.confidence, state.spec.metal.source = "gold", 1.0, Source.CUSTOMER_MODIFICATION
        words = " ".join(x for x in ((f"{colour} gold" if colour else None), (f"{karat}K" if karat else None)) if x)
        state.spec = state.spec.refresh(ctx.settings.ask_below_confidence, ctx.settings.flag_below_confidence)
        state.photo_note_colour = None  # the photo's guess was just corrected; it is not said again
        state.stock_refined, state.defer_to_stock = words, True
        state.match_done, state.stock_step, state.stock_options, state.stock_choice = False, None, [], None
        state.top_sku, state.stock_reasks, state.pending_fields, state.confirming = None, 0, [], []
        audit(ctx, state, "refine_stock_search", "policy", f"customer asked for {words} while choosing", None, {"change": words}, None, 0)
        return True
    if _MORE_OPTIONS.search(t) and state.stock_reasks < 1:  # said once; asking again is taken as no pick (the custom path, not a loop)
        state.stock_reasks += 1
        post_fixed(ctx, state, "help_more_options")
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


def guard_message(ctx: ToolContext, state: CaseState, kind: str | None) -> None:
    """One short line for an out-of-scope request or a request for a person; the choices appear with it."""
    if kind == "human":
        post_fixed(ctx, state, "help_human")
        state.escalation = "customer_asked_for_jeweller"
    elif kind == "unsupported":
        post_fixed(ctx, state, "help_unsupported")
        state.help_chips = True
        state.last_customer_text = None  # the next question must not respond to what was asked
    elif kind == "info":
        post_fixed(ctx, state, "help_info")
        state.last_customer_text = None


def _reask(state: CaseState) -> None:
    for f in state.pending_fields:
        if f not in policy.OPTIONAL_FIELDS:
            state.ask_attempts[f] = max(0, state.ask_attempts.get(f, 0) - 1)
    state.pending_fields, state.confirming = [], []


def note_stock_first(ctx: ToolContext, state: CaseState, text: str, required: list[str]) -> None:
    """'Show me the available ones, I will pick the size later': while questions are still open, go straight to the stock pieces."""
    if (ctx.settings.stock_choice_enabled and state.stock_step is None and not state.quote_id and state.spec is not None
            and not state.spec.karat_options  # two karats were asked for: that comparison is the answer, not the stock pieces
            and stock_choice.wants_stock_first(text)
            and (required or policy.outstanding_questions(state, ctx.settings.ask_below_confidence))):
        state.defer_to_stock = True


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
