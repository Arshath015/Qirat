"""The ten tools. Each is a typed function ``(ctx, input) -> output`` wrapping existing code.

Outputs carry ``confidence`` (or None where the step is deterministic bookkeeping) so the trace view
can show it. No tool writes a number into free text: customer-facing text comes from
app.messages.templates, and every outgoing message passes the number check.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import timedelta
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel

from app.db.models import Case, Inbox, JobTicket, Outbox, PriceBook, QuoteRow, RateWatch, Reminder
from app.llm.base import LLMProviderError
from app.approval.service import ApprovalError
from app.inventory.match import MatchResult, match
from app.messages.history import recent_conversation
from app.messages import templates as T
from app.numcheck.check import NumberCheckBlocked, check_text, guard
from app.preview.render import PreviewResult, render_preview as _render_preview
from app.pricing import engine
from app.pricing.repo import load_gold_rates, load_price_book
from app.pricing.types import (
    GoldRateRow, MissingInputError, PriceRequest, PricingError, Quote, QuoteKind, StoneRequest,
    MissingRateError,
    StaleRateError,
)
from app.spec import hedge, rules
from app.spec.extract import ExtractionResult, RawMultipleValues, extract
from app.spec.schema import KARATS, Spec

from .core import ToolContext, next_id, tool

_logger = logging.getLogger(__name__)


# ---------------------------------------------------------------- extract_spec
class ExtractSpecIn(BaseModel):
    text: str = ""
    language: str = "en"
    image_path: str | None = None  # reference photo already stored by the intake layer
    existing_spec: Spec | None = None
    answering_field: str | None = None  # set when ``text`` is a reply to a question
    asked: list[str] = []  # fields the shop just asked about (context for understanding a short reply)
    suggestion: str | None = None  # a proposal awaiting the customer's answer, in words
    confirm_fields: list[str] = []  # fields the customer just confirmed with a plain "yes"
    confirming_fields: list[str] = []  # fields awaiting a semantic confirmation from the customer's current message
    conversation_history: list[dict[str, str]] = []
    recent_answered_topic: str | None = None
    recent_answered_karats: list[int] = []


class ExtractSpecOut(BaseModel):
    spec: Spec
    method: str
    events: list[str] = []
    accepts_suggestion: bool = False
    message_intent: str | None = None
    contains_question: bool = False
    question_topic: str | None = None
    requested_karats: list[int] = []
    requested_all_karats: bool = False
    selected_karat: int | None = None
    stock_browse: bool = False
    custom_build: bool = False
    confirmed_fields: list[str] = []
    multiple_values: list[RawMultipleValues] = []
    message_sentiment: str | None = None
    confidence: float | None = None


@tool("extract_spec", "Turn the customer's text and/or photo into a structured spec with per-field confidence.",
      ExtractSpecIn)
def extract_spec(ctx: ToolContext, inp: ExtractSpecIn) -> ExtractSpecOut:
    image = None
    refs: list[str] = []
    if inp.image_path:
        from pathlib import Path
        p = Path(inp.image_path)
        if p.is_file():
            image, refs = p.read_bytes(), [p.as_posix()]  # forward slashes: the jeweller console looks the file up by name
    res: ExtractionResult = extract(inp.text, llm=ctx.llm, settings=ctx.settings, image=image,
                                    existing=inp.existing_spec, language=inp.language,
                                    answering_field=inp.answering_field, reference_images=refs,
                                    asked=inp.asked, suggestion=inp.suggestion, confirm_fields=inp.confirm_fields,
                                    confirming_fields=inp.confirming_fields,
                                    conversation_history=inp.conversation_history,
                                    recent_answered_topic=inp.recent_answered_topic,
                                    recent_answered_karats=inp.recent_answered_karats)
    return ExtractSpecOut(spec=res.spec, method=res.method.value, events=res.events,
                          accepts_suggestion=res.accepts_suggestion, message_intent=res.message_intent,
                          contains_question=res.contains_question, question_topic=res.question_topic,
                          requested_karats=res.requested_karats,
                          requested_all_karats=res.requested_all_karats, selected_karat=res.selected_karat,
                          stock_browse=res.stock_browse, custom_build=res.custom_build,
                          confirmed_fields=res.confirmed_fields,
                          multiple_values=res.multiple_values,
                          message_sentiment=res.message_sentiment,
                          confidence=res.spec.overall_confidence)


# ---------------------------------------------------------------- ask_customer
class AskIn(BaseModel):
    spec: Spec
    language: str = "en"
    case_id: str | None = None
    already_asked: list[str] = []
    customer_said: str | None = None  # the customer's latest message, so the wording can respond to it
    recent_answered_topic: str | None = None
    photo_colour: str | None = None  # the metal colour read from their photo, to confirm in the same message
    budget_ok: bool = False  # the conversation is already under way and every required question is settled


class Question(BaseModel):
    field: str
    text: str  # the deterministic wording for this one question (the fallback)


class SuggestionOut(BaseModel):
    """A budget-fitted centre-stone size proposed to the customer. Every figure is a pricing-engine quote."""

    carat: Decimal
    stone_type: str
    total_low: Decimal
    total_high: Decimal


class AskOut(BaseModel):
    questions: list[Question]
    done: bool
    message: str | None = None  # the single message sent to the customer
    composed_by: str | None = None  # "llm" | "template"
    composed_note: str | None = None  # why the template was used, when it was
    selected_by: str | None = None
    selection_note: str | None = None
    suggestion: SuggestionOut | None = None
    confirming: list[str] = []  # fields asked as "is it X?" because the customer's value was hedged
    confidence: float | None = None


_ASK_FALLBACK_ORDER = (
    "piece_type", "karat", "size", "stone_type", "stone_carat", "side_stone_type", "side_stone_carat", "colour",
)
_STONE_NAMES = {"en": {"diamond": "diamond", "ruby": "ruby", "sapphire": "sapphire", "emerald": "emerald",
                       "pearl": "pearl", "moissanite": "moissanite"},
                "ar": {"diamond": "ألماس", "ruby": "ياقوت", "sapphire": "سفير", "emerald": "زمرد", "pearl": "لؤلؤ",
                       "moissanite": "موزانيت"}}
# the phrase used inside a sentence; Arabic carries the word "stone" so every phrase reads as a noun phrase
_STONE_WORDS = {"en": {**_STONE_NAMES["en"], "": "centre stone"},
                "ar": {k: f"حجر {v}" for k, v in _STONE_NAMES["ar"].items()} | {"": "الحجر الرئيسي"}}


def _stone_phrase(spec: Spec, lang: str) -> str:
    """Name the stone only once the customer has confirmed its type; until then say "centre stone" (F1.3: the agent
    must not present its own guess as fact)."""
    c = _centre(spec)
    typ = c.type if c and c.p("type").confidence >= 0.75 and c.type != "unknown" else ""
    return _STONE_WORDS[lang].get(typ, _STONE_WORDS[lang][""])


def _centre(spec: Spec):
    return next((s for s in spec.stones.value or [] if s.role == "center"), None)


def _fallback_question_field(needed: list[str], spec: Spec) -> str:
    order = {field: index for index, field in enumerate(_ASK_FALLBACK_ORDER)}
    if spec.language == "ar" and spec.piece_type.value == "ring":
        order["size"], order["karat"] = 1, 2
    if spec.stone_type_candidates:
        order["stone_type"], order["size"] = 2, 3
    return min(needed, key=lambda field: order.get(field, 99))


def _choose_question_field(ctx: ToolContext, inp: AskIn, needed: list[str]) -> tuple[str, str, str | None]:
    fallback = _fallback_question_field(needed, inp.spec)
    customer_text = rules.prepare(inp.customer_said or "")
    malformed_empty_article_opening = bool(re.search(
        r"\bi need (?:a|an) of\b.*\bring\b",
        customer_text,
    ))
    open_choice = next((f for f, offered in (("karat", inp.spec.karat_candidates), ("size", inp.spec.size_candidates),
                                             ("stone_carat", inp.spec.carat_candidates)) if offered and f in needed), None)
    if open_choice:
        return open_choice, "fallback", "the customer offered two values for this field: ask which one"
    if malformed_empty_article_opening and inp.spec.piece_type.value == "ring" and "size" in needed:
        return "size", "fallback", "explicit custom ring opening: collect the ring size first"
    if (len(needed) < 2 or ctx.llm is None or not ctx.settings.planner_use_llm
            or ctx.settings.llm_provider == "fake"):
        return fallback, "fallback", None

    prompt = json.dumps({
        "customer_message": inp.customer_said,
        "recent_conversation": recent_conversation(ctx.session, inp.case_id) if inp.case_id else [],
        "known_spec": _facts(inp.spec, []),
        "candidate_fields": sorted(needed),
        "previously_asked": inp.already_asked,
        "instruction": (
            "Choose the single missing detail that is most useful to ask for next, using the customer conversation "
            "and request context. Do not follow a fixed sequence. If the customer interrupted an unanswered question "
            "to ask something, continue with that same unresolved detail before moving to unrelated missing fields. "
            "Return only JSON: {\"field\": one candidate field}."
        ),
    }, ensure_ascii=False)
    try:
        response = ctx.llm.generate_json(
            "Select one eligible next question for a jewellery order. Never invent a field or choose outside the candidates.",
            prompt,
            model=ctx.settings.llm_primary_model,
        )
    except LLMProviderError:
        _logger.warning("LLM next-question selection failed; using the safe fallback.")
        return fallback, "fallback", "LLM selection call failed"

    try:
        result = json.loads(response)
    except json.JSONDecodeError:
        _logger.warning("LLM next-question selection returned invalid JSON; using the safe fallback.")
        return fallback, "fallback", "LLM selection returned invalid JSON"
    field = result.get("field") if isinstance(result, dict) else None
    if field not in needed:
        _logger.warning("LLM next-question selection returned an ineligible field; using the safe fallback.")
        return fallback, "fallback", "LLM selection returned an ineligible field"
    return field, "llm", None


def _budget_suggestion(ctx: ToolContext, spec: Spec) -> SuggestionOut | None:
    """With a budget, karat, piece and a centre stone of unknown size: the largest standard size that fits the budget."""
    from app.pricing.suggest import stone_request_for_fit, suggest_centre_carat
    c = _centre(spec)
    if not (spec.budget_aed.present and spec.karat.present and spec.piece_type.present and c and c.carat_each is None):
        return None
    built = stone_request_for_fit(spec.stones.value, spec.karat.value, spec.piece_type.value)
    if built is None:
        return None
    base, idx = built
    sug = suggest_centre_carat(base, idx, load_price_book(ctx.session), load_gold_rates(ctx.session), ctx.now(),
                               spec.budget_aed.value, vat_rate=ctx.settings.vat_rate, max_rate_age=_max_age(ctx))
    if sug is None:
        return None
    return SuggestionOut(carat=sug.carat, stone_type=sug.stone_type, total_low=sug.quote.total_low,
                         total_high=sug.quote.total_high)


def _is_confirm(spec: Spec, field: str) -> bool:
    """True when the question is a read-back of a value we already have (it is present but unconfirmed)."""
    if field == "side_stone_carat":
        s = spec.side_target(field)
        return bool(s and s.carat_each is not None)
    if {"karat": spec.karat_candidates, "size": spec.size_candidates, "stone_carat": spec.carat_candidates}.get(field):
        return False
    return not spec.is_missing(field)


def _confirm_part(field: str, spec: Spec, lang: str) -> tuple[str, dict]:
    """A value the customer gave with a hedge is read back to them to confirm (their own value, formatted by code)."""
    c = _centre(spec)
    stone = _stone_phrase(spec, lang)
    if field == "karat":
        return "confirm_karat", {"karat_value": spec.karat.value}
    if field == "size":
        return "confirm_size", {"size_value": spec.size.value.number}
    if field == "stone_carat":
        return "confirm_stone_carat", {"stone": stone, "carat_value": c.carat_each}
    if field == "stone_type":
        # the guess is offered as a question ("is it a ruby, or a different stone?"), never stated as fact
        return "confirm_stone_type", {"stone_name": _STONE_NAMES[lang].get(c.type, c.type) if c else ""}
    if field == "colour":
        return "confirm_colour", {"colour": T.COLOURS[lang].get(spec.colour.value, spec.colour.value)}
    return "confirm_piece_type", {"piece": T.PIECES[lang].get(spec.piece_type.value, spec.piece_type.value)}


def _side(spec: Spec, field: str):
    return spec.side_target(field)


def _part(field: str, spec: Spec, lang: str, suggestion: SuggestionOut | None,
          recent_answered_topic: str | None = None) -> tuple[str, dict]:
    """(template name, variables) for one question. Numbers here are constants or engine/customer figures."""
    if field == "stone_type" and len(spec.stone_type_candidates) >= 2:
        names = [_STONE_NAMES[lang].get(name, name) for name in spec.stone_type_candidates[:2]]
        if spec.stone_type_both_clarify:
            return "ask_stone_type_both_clarify", {"stone_a": names[0], "stone_b": names[1]}
        return "ask_stone_type_choice", {"stone_a": names[0], "stone_b": names[1]}
    if field in ("side_stone_type", "side_stone_carat"):
        s = _side(spec, field)
        # never print a number nobody gave: until a count exists the question is asked about "the side stones"
        counted = bool(s and s.count_known)
        n = s.count if counted else None
        known = bool(s and s.type not in ("", "unknown") and s.p("type").confidence >= 0.75)
        g = "" if counted else "_generic"
        if not spec.is_missing(field) and not (field == "side_stone_carat" and s and s.carat_each is None):
            if field == "side_stone_type":
                v = {"stone_name": _STONE_NAMES[lang].get(s.type, s.type)}
                return f"confirm_side_stone_type{g}", ({"count": n, **v} if counted else v)
            v = {"carat_value": s.carat_each}
            return f"confirm_side_stone_carat{g}", ({"count": n, **v} if counted else v)
        if field == "side_stone_type":
            return ("ask_side_stone_type", {"count": n}) if counted else ("ask_side_stone_type_generic", {})
        if counted and known:
            if n == 1:
                return "ask_side_stone_carat_one", {"stone": _STONE_WORDS[lang].get(s.type, "") or ("stone" if lang == "en" else "الحجر")}
            word = _STONE_WORDS[lang].get(s.type, "")
            return "ask_side_stone_carat", {"count": n, "stone": word + "s" if lang == "en" and word and not word.endswith("s") and n > 1 else word}
        return "ask_side_stone_carat_generic", {}
    offered_two = {"karat": spec.karat_candidates, "size": spec.size_candidates, "stone_carat": spec.carat_candidates}.get(field)
    if (field not in ("budget_aed", "side_stone_type", "side_stone_carat") and not spec.is_missing(field)
            and not offered_two):
        return _confirm_part(field, spec, lang)
    if field == "size":
        if spec.size_candidates:  # "6 or 7": offer exactly those, once, instead of repeating the same question
            sep = " or " if lang == "en" else " أو "
            return "ask_size_clarify", {"size_options": sep.join(T.format_number(c, lang) for c in spec.size_candidates)}
        return ("ask_size_ring" if spec.piece_type.value in (None, "ring") else
                "ask_size_bangle" if spec.piece_type.value == "bangle" else "ask_size_length"), {}
    if field == "karat":
        if spec.karat_candidates:  # "18 or 21": offer exactly those, instead of repeating the whole list
            sep = " or " if lang == "en" else " أو "
            names = [f"{T.format_number(k, lang)}K" if lang == "en" else T.format_number(k, lang) for k in spec.karat_candidates]
            return "ask_karat_clarify", {"karat_options": sep.join(names)}
        if recent_answered_topic == "gold_rates":
            return "ask_karat_after_rates", {}
        return "ask_karat", {"karat_options": T.karat_options(lang)}
    if field == "stone_carat":
        stone = _stone_phrase(spec, lang)
        if spec.carat_candidates:  # "3 or 4": offer exactly those, instead of the same question again
            sep = " or " if lang == "en" else " أو "
            return "ask_stone_carat_clarify", {"stone": stone, "carat_options": sep.join(T.format_number(c, lang) for c in spec.carat_candidates)}
        if suggestion:
            return "ask_stone_carat_fit", {"budget": spec.budget_aed.value, "stone": stone,
                                           "suggested_carat": suggestion.carat, "suggested_low": suggestion.total_low,
                                           "suggested_high": suggestion.total_high}
        return "ask_stone_carat", {"stone": stone, "carat_options": T.carat_options(lang)}
    if field == "budget_aed":
        return "ask_budget", {}
    return f"ask_{field}", {}


def _facts(spec: Spec, fields: list[str]) -> dict:
    from app.spec.extract import describe
    names = {"piece_type": "the type of piece", "karat": "the gold karat", "size": "the size", "colour": "the gold colour",
             "stone_type": "which stone the centre stone is", "stone_carat": "the centre stone size in carat",
             "budget_aed": "an optional budget"}
    facts = {"ask_about": [names.get(f, f) for f in fields], "already_understood": describe(spec),
             "customer_wants_centre_stone": spec.centre_stone_change.value if spec.centre_stone_change.present else None}
    if spec.stone_type_candidates:
        facts["customer_considering_stones"] = list(spec.stone_type_candidates)
    return facts


@tool("ask_customer", "Ask only for fields that are missing or low-confidence, in one natural message.", AskIn)
def ask_customer(ctx: ToolContext, inp: AskIn) -> AskOut:
    from app.messages.speak import speak_many
    needed = [f for f in inp.spec.needs_question(ctx.settings.ask_below_confidence) if f not in inp.already_asked]
    # The stone-size question is better with a budget-fitted suggestion, which needs the karat and piece type first.
    if "stone_carat" in needed and inp.spec.budget_aed.present and ({"karat", "piece_type", "stone_type"} & set(needed)):
        needed.remove("stone_carat")
    # Budget is optional: asked once, on its own, only after every required question (karat, size, stones...) is settled.
    if inp.budget_ok and not needed and not inp.spec.budget_aed.present and "budget_aed" not in inp.already_asked:
        needed = ["budget_aed"]
    # ONE field per message, always. Earlier versions asked up to two due fields in one message (max_questions=2), and a
    # later patch only separated read-backs from open questions, so "is it 18K, and is the centre stone a diamond?" still
    # went out as one message and one "yes" could not be told apart from two answers.
    if not needed:
        return AskOut(questions=[], done=True)
    field, selected_by, selection_note = _choose_question_field(ctx, inp, needed)
    chosen = [field]
    suggestion = _budget_suggestion(ctx, inp.spec) if "stone_carat" in chosen and inp.spec.is_missing("stone_carat") else None
    confirming = [f for f in chosen if f != "budget_aed" and _is_confirm(inp.spec, f)]
    parts = [_part(f, inp.spec, inp.language, suggestion, inp.recent_answered_topic) for f in chosen]
    if inp.photo_colour:
        parts.insert(0, ("photo_read", {"colour": inp.photo_colour}))
    if suggestion and chosen == ["stone_carat"] and hedge.message_hedged(inp.customer_said or ""):
        _, variables = parts[-1]
        parts[-1] = ("ask_stone_carat_fit_unsure", variables)
    questions = [Question(field=f, text=T.render(n, inp.language, **v))
                 for f, (n, v) in zip(chosen, parts[1:] if inp.photo_colour else parts)]
    extra = {}
    if inp.spec.budget_aed.present:  # the customer's own figure with its currency, as a ready-made phrase
        b = inp.spec.budget_aed.value
        extra = {"budget_text": f"{T.format_amount(b, inp.language, places=0 if b == b.to_integral() else 2)}"
                                + (" درهم" if inp.language == "ar" else "")}
        if inp.language != "ar":
            extra["budget_text"] = "AED " + extra["budget_text"]
    stated_karat = rules.extract_karat(rules.prepare(inp.customer_said or ""))
    if inp.spec.karat.present and stated_karat == inp.spec.karat.value:
        extra["karat"] = inp.spec.karat.value
    facts = _facts(inp.spec, chosen)
    if inp.spec.based_on_name:
        facts["based_on_design"] = inp.spec.based_on_name
    composed = speak_many(ctx, parts, inp.language, purpose="ask the customer these questions in one friendly message",
                          facts=facts, customer_said=inp.customer_said, extra_slots=extra or None)
    if inp.case_id:
        ctx.session.add(Outbox(case_id=inp.case_id, channel="chat", kind="question", language=inp.language,
                               body=composed.text, sent_at=ctx.now()))
        ctx.session.flush()
    return AskOut(questions=questions, done=False, message=composed.text, composed_by=composed.by,
                  composed_note=composed.why, selected_by=selected_by, selection_note=selection_note,
                  suggestion=suggestion, confirming=confirming)


# ---------------------------------------------------------------- get_gold_rate
class GoldRateIn(BaseModel):
    karat: int | None = None


class RateOut(BaseModel):
    id: str
    karat: int
    rate_aed_per_g: Decimal
    effective_at: str
    source: str
    age_hours: float
    stale: bool


class GoldRateOut(BaseModel):
    rates: list[RateOut]
    confidence: float | None = 1.0


def latest_rates(ctx: ToolContext, karat: int | None = None) -> list[GoldRateRow]:
    rows = load_gold_rates(ctx.session)
    now = ctx.now()
    out = []
    for k in KARATS if karat is None else (karat,):
        eligible = [r for r in rows if r.karat == k and r.effective_at <= now]
        if eligible:
            out.append(max(eligible, key=lambda r: (r.effective_at, r.id)))
    return out


@tool("get_gold_rate", "Read today's gold rate per karat from the rate log (and whether it is stale).", GoldRateIn)
def get_gold_rate(ctx: ToolContext, inp: GoldRateIn) -> GoldRateOut:
    now, limit = ctx.now(), ctx.settings.max_rate_age_hours
    rates = []
    for r in latest_rates(ctx, inp.karat):
        age = (now - r.effective_at).total_seconds() / 3600
        rates.append(RateOut(id=r.id, karat=r.karat, rate_aed_per_g=r.rate_aed_per_g,
                             effective_at=r.effective_at.isoformat(), source=r.source, age_hours=round(age, 2),
                             stale=limit is not None and age > limit))
    return GoldRateOut(rates=rates)


# ---------------------------------------------------------------- match_inventory
class MatchIn(BaseModel):
    spec: Spec


class PricedCandidate(BaseModel):
    reasons: list[str] = []  # why it is not an exact match
    sku: str
    name_en: str | None
    name_ar: str | None
    match_score: float
    reliable: bool
    total: Decimal | None  # exact price from the pricing engine, None if it could not be priced
    quote: Quote | None
    price_error: str | None = None
    price_pending: bool = False  # only today's gold rate is missing or stale: the piece can be shown, not priced
    image_path: str | None = None


class MatchOut(BaseModel):
    match: MatchResult
    candidates: list[PricedCandidate]
    confidence: float | None = None


@tool("match_inventory", "Score the spec against available stock and price the matching candidates.",
      MatchIn)
def match_inventory(ctx: ToolContext, inp: MatchIn) -> MatchOut:
    book, rates, now = load_price_book(ctx.session), load_gold_rates(ctx.session), ctx.now()
    res = match(inp.spec, book, on=now.date(), threshold=ctx.settings.match_auto_select_threshold,
                top_n=len(book) if ctx.settings.stock_choice_enabled else ctx.settings.match_top_n)
    age = _max_age(ctx)
    cands = []
    for c in res.candidates:
        quote, err, pending = None, None, False
        try:
            quote = engine.price(PriceRequest(sku=c.sku), book, rates, now, vat_rate=ctx.settings.vat_rate,
                                 currency=ctx.settings.currency, max_rate_age=age)
        except (StaleRateError, MissingRateError) as e:
            err, pending = str(e), True  # the piece is fine; today's gold rate has not been entered
        except PricingError as e:
            err = str(e)
        cands.append(PricedCandidate(reasons=c.reasons, sku=c.sku, name_en=c.name_en, name_ar=c.name_ar, match_score=c.match_score,
                                     reliable=c.reliable, total=quote.total_low if quote else None, quote=quote,
                                     price_error=err, price_pending=pending, image_path=c.image_path))
    return MatchOut(match=res, candidates=cands,
                    confidence=res.candidates[0].match_score if res.candidates else 0.0)


def _max_age(ctx: ToolContext):
    h = ctx.settings.max_rate_age_hours
    return None if h is None else timedelta(hours=h)


# ---------------------------------------------------------------- price_quote
class PriceQuoteIn(BaseModel):
    case_id: str
    spec: Spec
    sku: str | None = None  # price a specific stock piece exactly
    confirmed_weight_g: Decimal | None = None
    making_override_aed: Decimal | None = None
    supersede_open: bool = True  # False when two quotes are prepared together (a bundle): the first must stay open


class PriceQuoteOut(BaseModel):
    status: Literal["ok", "needs_input", "refused"]
    quote_id: str | None = None
    quote: Quote | None = None
    version: int | None = None
    error: str | None = None
    missing: str | None = None
    confidence: float | None = None


def spec_to_request(spec: Spec, sku: str | None, confirmed_weight_g, making_override_aed) -> PriceRequest:
    size_class = "medium"
    if spec.size_deferred:
        pass  # medium: the weight band the estimate is built on; the jeweller confirms the real size
    elif spec.size.present and spec.size.value.kind == "length_cm":
        n = spec.size.value.number
        size_class = "small" if n <= 16 else "medium" if n <= 19 else "large"
    stones = []
    for s in spec.stones.value or []:
        if s.type in ("", "unknown") or (s.role == "side" and not s.claimed):
            continue  # seen only in the photo: listed for the jeweller (see photo_stone_note), never priced on a guess
        if s.role == "center" and s.carat_each is None and spec.carat_deferred:
            continue  # "idk, like the image": the jeweller sizes this stone from the photo; the estimate leaves it out and says so
        stones.append(StoneRequest(type=s.type, quality=s.quality, count=s.count, carat_each=s.carat_each, role=s.role))
    return PriceRequest(sku=sku, karat=spec.karat.value, piece_type=spec.piece_type.value, size_class=size_class,
                        stones=stones, confirmed_weight_g=confirmed_weight_g, making_override_aed=making_override_aed)


def photo_stone_note(spec: Spec) -> tuple[list[str], str | None]:
    """Stones that only the photo shows (halo, pave, channel...) are not in the price. Returns (flags, assumption text)."""
    n = sum(s.count for s in spec.stones.value or [] if s.role == "side" and not s.claimed)
    if not n:
        return [], None
    return (["photo_side_stones_unpriced"],
            f"About {n} small stones visible in the reference photo are NOT included in this price; the jeweller confirms "
            "their type and size and prices them.")


def apply_spec_notes(quote: Quote, spec: Spec, notes: list[str]) -> list[str]:
    """Record on the quote what was left out of the price, and return the flags to store with it."""
    flags, assumption = photo_stone_note(spec)
    if assumption and assumption not in quote.assumptions:
        quote.assumptions.append(assumption)
    return [*notes, *flags]


def price_request_to_quote(ctx: ToolContext, req: PriceRequest) -> tuple[Quote, list[str]]:
    """Run the engine. Side stones that cannot be priced (no carat given) are left out and flagged,
    never guessed; a centre stone without a carat raises MissingInputError."""
    book, rates = load_price_book(ctx.session), load_gold_rates(ctx.session)
    notes: list[str] = []
    try:
        q = engine.price(req, book, rates, ctx.now(), vat_rate=ctx.settings.vat_rate,
                         currency=ctx.settings.currency, max_rate_age=_max_age(ctx))
    except MissingInputError:
        # A missing centre-stone carat is a question for the customer; side stones are left out and flagged.
        centre = next((s for s in req.stones if s.role == "center"), None)
        if centre is not None and centre.carat_each is None:
            raise  # a missing CENTRE carat is a question for the customer (and is asked before pricing is attempted)
        priced = [s for s in req.stones if s.carat_each is not None]
        if len(priced) == len(req.stones):
            raise
        req = req.model_copy(update={"stones": priced})
        notes.append("side_stones_unpriced")
        q = engine.price(req, book, rates, ctx.now(), vat_rate=ctx.settings.vat_rate,
                         currency=ctx.settings.currency, max_rate_age=_max_age(ctx))
        q.assumptions.append("Side stones are not included; the jeweller will price them.")
    return q, notes


@tool("price_quote", "Compute the price with the pricing engine (exact for stock, a range for custom).", PriceQuoteIn)
def price_quote(ctx: ToolContext, inp: PriceQuoteIn) -> PriceQuoteOut:
    if inp.spec.metal.present and inp.spec.metal.value != "gold":
        return PriceQuoteOut(status="refused", error=f"Only gold pieces are priced automatically; "
                             f"{inp.spec.metal.value} needs the jeweller to price it.")
    req = spec_to_request(inp.spec, inp.sku, inp.confirmed_weight_g, inp.making_override_aed)
    try:
        quote, notes = price_request_to_quote(ctx, req)
    except MissingInputError as e:
        return PriceQuoteOut(status="needs_input", error=str(e),
                             missing="stone_carat" if "arat" in str(e) else "input")
    except PricingError as e:
        return PriceQuoteOut(status="refused", error=str(e))

    now = ctx.now()
    for old in ctx.session.query(QuoteRow).filter(QuoteRow.case_id == inp.case_id,
                                                   QuoteRow.status.in_(["draft", "pending_approval"])):
        if inp.supersede_open:
            old.status = "superseded"
    version = ctx.session.query(QuoteRow).filter(QuoteRow.case_id == inp.case_id).count() + 1
    qid = next_id(ctx.session, QuoteRow, "Q", now)
    # (a stock piece's own stones are all priced; the "stones seen in your photo are not included" note is for custom estimates)
    flags = [*inp.spec.flags, *(apply_spec_notes(quote, inp.spec, notes) if inp.sku is None else notes)]
    centre0 = inp.spec.centre_stone()
    if inp.spec.carat_deferred and centre0 is not None and centre0.carat_each is None and inp.sku is None:
        stone_note = (f"The centre stone ({centre0.type}) is NOT included in this estimate: the customer does not know its size and "
                      "wants it like the reference photo. The jeweller sizes and prices it.")
        if stone_note not in quote.assumptions:
            quote.assumptions.append(stone_note)
    if inp.spec.engraving.present:
        engr = f'Engraving ("{inp.spec.engraving.value}") is not included in this price; the jeweller confirms its cost.'
        if engr not in quote.assumptions:
            quote.assumptions.append(engr)
    if inp.spec.based_on_sku and inp.sku is None:
        based = (f"A custom piece made like stock piece {inp.spec.based_on_sku} ({inp.spec.based_on_name}), with the changes the customer "
                 "asked for. Its price is an estimate for the custom piece, not the stock piece's price.")
        if based not in quote.assumptions:
            quote.assumptions.append(based)
    if inp.spec.size_deferred and inp.sku is None:
        quote_note = ("Size not confirmed yet: this estimate assumes a medium size. The jeweller confirms your size before the "
                      "piece is made, and the price can change slightly with it.")
        if quote_note not in quote.assumptions:
            quote.assumptions.append(quote_note)
    budget = inp.spec.budget_aed.value if inp.spec.budget_aed.present else None
    if budget is not None:  # the customer's own number, compared in code; the jeweller decides what to do
        if quote.total_low > budget:
            flags.append("over_budget")
        elif quote.total_high > budget:
            flags.append("may_exceed_budget")
    ctx.session.add(QuoteRow(
        id=qid, case_id=inp.case_id, version=version, kind=quote.kind.value, status="draft",
        quote_json=quote.model_dump(mode="json"), spec_json=inp.spec.model_dump(mode="json"),
        request_json=req.model_dump(mode="json"), flags_json=flags, created_at=now))
    ctx.session.flush()
    return PriceQuoteOut(status="ok", quote_id=qid, quote=quote, version=version,
                         confidence=inp.spec.overall_confidence)


# ---------------------------------------------------------------- render_preview
class PreviewIn(BaseModel):
    case_id: str
    spec: Spec
    quote_id: str | None = None
    timeout_seconds: float | None = None


class PreviewOut(BaseModel):
    preview: PreviewResult
    confidence: float | None = None


@tool("render_preview", "Render an illustration (and demo 3D model). Has a timeout and never blocks a quote.",
      PreviewIn)
def render_preview(ctx: ToolContext, inp: PreviewIn) -> PreviewOut:
    from pathlib import Path
    ref = None
    for p in inp.spec.reference_images:
        if Path(p).is_file():
            ref = Path(p).read_bytes()
            break
    res = _render_preview(inp.spec, settings=ctx.settings, media_dir=ctx.media_dir, case_id=inp.case_id,
                          reference=ref, timeout=inp.timeout_seconds)
    if inp.quote_id:
        row = ctx.session.get(QuoteRow, inp.quote_id)
        if row is not None:
            row.preview_json = res.model_dump(mode="json")
            ctx.session.flush()
    return PreviewOut(preview=res, confidence=None)


# ---------------------------------------------------------------- request_approval
class ApprovalIn(BaseModel):
    quote_id: str


class ApprovalOut(BaseModel):
    quote_id: str
    status: str
    flags: list[str]
    needs_close_look: bool
    confidence: float | None = None


@tool("request_approval", "Put the quote in the jeweller's approval queue. Nothing is sent until it is approved.",
      ApprovalIn)
def request_approval(ctx: ToolContext, inp: ApprovalIn) -> ApprovalOut:
    row = ctx.session.get(QuoteRow, inp.quote_id)
    if row is None:
        raise ApprovalError(f"Unknown quote {inp.quote_id}.")
    if row.status not in ("draft", "pending_approval"):
        raise ApprovalError(f"Quote {inp.quote_id} is {row.status}; it cannot be (re)submitted.")
    row.status = "pending_approval"
    flags = list(row.flags_json or [])
    if row.preview_json and row.preview_json.get("status") not in (None, "ok"):
        flags.append(f"preview:{row.preview_json['status']}")
    row.flags_json = flags
    ctx.session.flush()
    return ApprovalOut(quote_id=row.id, status=row.status, flags=flags,
                       needs_close_look=any(f.startswith(("low_confidence", "missing", "side_stones", "over_budget", "may_exceed", "implausible", "unsupported",
                                                                          "unconfirmed", "photo:colour_conflict", "photo:two_tone")) for f in flags))


# ---------------------------------------------------------------- send_quote
class SendIn(BaseModel):
    quote_id: str
    channel: str = "chat"
    language: str | None = None
    previous_quote_id: str | None = None  # set when this is a re-price update
    customer_said: str | None = None


class SendOut(BaseModel):
    status: Literal["sent", "blocked", "not_approved"]
    message: str | None = None
    pdf_path: str | None = None
    detail: str | None = None
    composed_by: str | None = None
    confidence: float | None = None


@tool("send_quote", "Send the approved quote (message + PDF). Refuses unless approved and the number check passes.",
      SendIn)
def send_quote(ctx: ToolContext, inp: SendIn) -> SendOut:
    row = ctx.session.get(QuoteRow, inp.quote_id)
    if row is None or row.status != "approved":
        return SendOut(status="not_approved",
                       detail=f"Quote {inp.quote_id} is {row.status if row else 'unknown'}; only approved quotes are sent.")
    quote = Quote.model_validate(row.quote_json)
    spec = Spec.model_validate(row.spec_json) if row.spec_json else Spec()
    case = ctx.session.get(Case, row.case_id)
    lang = inp.language or (case.language if case else None) or spec.language or "en"
    previous = None
    if inp.previous_quote_id:
        prev = ctx.session.get(QuoteRow, inp.previous_quote_id)
        previous = Quote.model_validate(prev.quote_json) if prev else None
    budget = [spec.budget_aed.value] if spec.budget_aed.present else []
    from app.messages.speak import speak
    name, vars = T.quote_vars(quote, lang, ref=row.id, piece_type=spec.piece_type.value, previous=previous)
    composed = speak(ctx, name, lang, purpose="send the customer their quote" if not previous else
                     "tell the customer their quote was updated because the gold rate changed",
                     facts={"kind": quote.kind.value, "is_update": previous is not None,
                            "estimate_note": quote.kind.value == "range"},
                     customer_said=inp.customer_said, required=T.QUOTE_REQUIRED[name], **vars)
    body = composed.text
    # The old totals appear in a re-price message; they are numbers the engine produced earlier.
    extra = [previous.total_low, previous.total_high] if previous else []
    try:
        guard(ctx.session, body, quote, target="message", ref=row.id, customer_numbers=[*budget, *extra])
        pdf_path = None
        if ctx.pdf_renderer is not None:
            pdf_path, pdf_text = ctx.pdf_renderer(ctx, row, quote, lang)
            guard(ctx.session, pdf_text, quote, target="pdf", ref=row.id, customer_numbers=[*budget, *extra])
    except NumberCheckBlocked as e:
        return SendOut(status="blocked", detail=str(e))
    ctx.session.add(Outbox(case_id=row.case_id, quote_id=row.id, channel=inp.channel,
                           kind="reprice" if previous else "quote", language=lang, body=body, pdf_path=pdf_path,
                           sent_at=ctx.now()))
    row.status = "sent"
    ctx.session.flush()
    return SendOut(status="sent", message=body, pdf_path=pdf_path, composed_by=composed.by)


# ---------------------------------------------------------------- create_job_ticket
class TicketIn(BaseModel):
    quote_id: str
    notes: str | None = None


class TicketOut(BaseModel):
    ticket_id: str
    quote_id: str
    status: str
    confidence: float | None = None


@tool("create_job_ticket", "Open the workshop job with the spec and reference images (needs an approved quote).",
      TicketIn)
def create_job_ticket(ctx: ToolContext, inp: TicketIn) -> TicketOut:
    row = ctx.session.get(QuoteRow, inp.quote_id)
    if row is None or row.status not in ("approved", "sent", "accepted"):
        raise ApprovalError(f"Quote {inp.quote_id} must be approved before a job ticket is opened.")
    quote = Quote.model_validate(row.quote_json)
    existing = ctx.session.query(JobTicket).filter(JobTicket.case_id == row.case_id).first()
    if existing:  # one workshop job per case: a re-priced quote updates it instead of opening a second
        if existing.quote_id != row.id:
            existing.quote_id, existing.spec_json = row.id, row.spec_json or existing.spec_json
            existing.target_weight_g = quote.weight_low_g if quote.kind is QuoteKind.EXACT else None
            existing.notes = ((existing.notes or "") + f" Re-priced: now {row.id}.").strip()
            ctx.session.flush()
        return TicketOut(ticket_id=existing.id, quote_id=row.id, status=existing.status)
    spec = row.spec_json or {}
    tid = next_id(ctx.session, JobTicket, "JT", ctx.now())
    ctx.session.add(JobTicket(
        id=tid, case_id=row.case_id, quote_id=row.id, status="open", spec_json=spec,
        reference_images_json=spec.get("reference_images") or [],
        target_weight_g=quote.weight_low_g if quote.kind is QuoteKind.EXACT else None,
        notes=inp.notes, created_at=ctx.now()))
    if quote.sku:  # an accepted stock piece is no longer in stock for anyone else
        piece = ctx.session.query(PriceBook).filter(PriceBook.sku == quote.sku, PriceBook.row_type == "stock_piece").first()
        if piece is not None and piece.stock_qty is not None:
            piece.stock_qty = max(0, piece.stock_qty - 1)
    from app.messages.speak import speak
    case = ctx.session.get(Case, row.case_id)
    lang = case.language if case and case.language in T.TEMPLATES else "en"
    composed = speak(ctx, "order_confirmed", lang, purpose="confirm the order and give the reference", ref=tid)
    ctx.session.add(Outbox(case_id=row.case_id, channel="chat", kind="status", language=lang, body=composed.text, sent_at=ctx.now()))
    ctx.session.flush()
    return TicketOut(ticket_id=tid, quote_id=row.id, status="open")


# ---------------------------------------------------------------- watch_rate
class WatchIn(BaseModel):
    quote_id: str
    threshold_pct: Decimal | None = None
    follow_up_days: int = 2


class WatchOut(BaseModel):
    watch_id: int
    reminder_id: int | None
    baseline_rate: Decimal
    threshold_pct: Decimal
    confidence: float | None = None


@tool("watch_rate", "Watch the gold rate for this quote's karat and set a follow-up reminder.", WatchIn)
def watch_rate(ctx: ToolContext, inp: WatchIn) -> WatchOut:
    row = ctx.session.get(QuoteRow, inp.quote_id)
    if row is None:
        raise ApprovalError(f"Unknown quote {inp.quote_id}.")
    quote = Quote.model_validate(row.quote_json)
    existing = ctx.session.query(RateWatch).filter(RateWatch.quote_id == row.id, RateWatch.status == "active").first()
    if existing:
        return WatchOut(watch_id=existing.id, reminder_id=None, baseline_rate=existing.baseline_rate,
                        threshold_pct=existing.threshold_pct)
    pct = inp.threshold_pct if inp.threshold_pct is not None else ctx.settings.reprice_threshold_pct
    now = ctx.now()
    w = RateWatch(quote_id=row.id, case_id=row.case_id, karat=quote.karat, baseline_rate_id=quote.gold_rate_id,
                  baseline_rate=quote.gold_rate_aed_per_g, threshold_pct=pct, created_at=now)
    r = Reminder(case_id=row.case_id, quote_id=row.id, kind="follow_up", due_at=now + timedelta(days=inp.follow_up_days))
    ctx.session.add_all([w, r])
    ctx.session.flush()
    return WatchOut(watch_id=w.id, reminder_id=r.id, baseline_rate=w.baseline_rate, threshold_pct=pct)
