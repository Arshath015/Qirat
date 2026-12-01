"""The contract every customer turn must meet, enforced in one place after the planner has done its work.

  1. Never silent: a customer message always gets at least one reply, and that reply says where things really stand.
  2. What the customer just told us is acknowledged, in words built by code from the spec that was actually recorded, so the
     reply can never claim something the customer did not say (or miss that a detail was taken in).

All wording here is fixed template text. Nothing is generated.
"""
from __future__ import annotations

from decimal import Decimal

from app.db.models import NumberCheckLog, Outbox
from app.messages import templates as T
from app.messages.greetings import strip_greeting
from app.numcheck.check import check_text
from app.numcheck.format import format_amount, format_number
from app.spec.schema import CONF_STATED, Source, Spec
from app.tools.core import ToolContext

from .state import CaseState

_CUSTOMER_SOURCES = (Source.TEXT, Source.CUSTOMER_ANSWER, Source.CUSTOMER_MODIFICATION)
_STONES = {"en": {"diamond": "diamond", "ruby": "ruby", "sapphire": "sapphire", "emerald": "emerald", "pearl": "pearl",
                  "moissanite": "moissanite"},
           "ar": {"diamond": "ألماس", "ruby": "ياقوت", "sapphire": "سفير", "emerald": "زمرد", "pearl": "لؤلؤ",
                  "moissanite": "موزانيت"}}
# messages that already read the details back to the customer: a second acknowledgement would only repeat them
_READS_BACK = ("confirm", "confirm_change", "pick_confirm", "quantity_confirm", "multi_order_confirm", "budget_range")


def _lang(state: CaseState) -> str:
    return state.language if state.language in T.TEMPLATES else "en"


def _said(attr, ask_below: float) -> bool:
    return bool(attr.present and attr.source in _CUSTOMER_SOURCES and attr.confidence >= ask_below and not attr.hedged)


def customer_facts(spec: Spec | None, lang: str, ask_below: float) -> dict[str, tuple[str, str]]:
    """{field: (comparison value, phrase)} for every detail the customer themselves stated or confirmed."""
    if spec is None:
        return {}
    ask_below = max(ask_below, CONF_STATED - 0.15)  # a model's inference (however it is sourced) is never said back as theirs
    ar = lang == "ar"
    facts: dict[str, tuple[str, str]] = {}
    if _said(spec.piece_type, ask_below) and spec.piece_type.value in T.PIECES[lang]:
        facts["piece_type"] = (spec.piece_type.value, T.PIECES[lang][spec.piece_type.value])
    if _said(spec.karat, ask_below):
        k = format_number(spec.karat.value, lang)
        facts["karat"] = (str(spec.karat.value), f"ذهب عيار {k}" if ar else f"{k}K gold")
    if _said(spec.colour, ask_below):
        c = T.COLOURS[lang].get(spec.colour.value, spec.colour.value)
        facts["colour"] = (spec.colour.value, f"ذهب {c}" if ar else f"{c} gold")
    if spec.size_deferred:
        facts["size"] = ("later", "المقاس يحدد لاحقاً" if ar else "size to be confirmed later")
    elif _said(spec.size, ask_below):
        n = format_number(spec.size.value.number, lang)
        kind = spec.size.value.kind
        phrase = (f"مقاس {n}" if ar else f"size {n}")
        if kind == "length_cm":
            phrase = f"الطول {n} سم" if ar else f"length {n} cm"
        facts["size"] = (f"{kind}:{spec.size.value.number}", phrase)
    centre = spec.centre_stone()
    if centre is not None and centre.type not in ("", "unknown"):
        kind, carat = centre.p("type"), centre.p("carat")
        sources = {s.value for s in _CUSTOMER_SOURCES}
        if kind.source in sources and kind.confidence >= ask_below and not kind.hedged:
            name = _STONES[lang].get(centre.type, centre.type)
            sized = (centre.carat_each is not None and carat.source in sources and carat.confidence >= ask_below
                     and not carat.hedged)
            if sized:
                n = format_number(centre.carat_each, lang)
                phrase = f"{name} بوزن {n} قيراط" if ar else f"{n} carat {name}"
            else:
                phrase = name if ar else f"{name} centre stone"
            facts["stone"] = (f"{centre.type}:{centre.carat_each if sized else ''}", phrase)
    if _said(spec.budget_aed, ask_below):
        b = spec.budget_aed.value
        amount = format_amount(b, lang, places=0 if b == b.to_integral() else 2)
        facts["budget_aed"] = (str(b), f"ميزانية {amount} درهم" if ar else f"budget AED {amount}")
    return facts


def acknowledgement(before: Spec | None, after: Spec | None, lang: str, ask_below: float,
                    already_said: str) -> str | None:
    """One short sentence for what changed in this turn; None when nothing did, or the reply already says it."""
    old, new = customer_facts(before, lang, ask_below), customer_facts(after, lang, ask_below)
    added, changed = [], []
    for field, (value, phrase) in new.items():
        if field in old and old[field][0] == value:
            continue
        if field == "piece_type" and before is not None and before.piece_type.value == after.piece_type.value:
            continue  # only the confidence in it moved
        marker = phrase.replace("budget ", "").replace("ميزانية ", "")
        if field in ("budget_aed", "stone") and marker in already_said:
            continue
        had = field in old or (before is not None and field == "stone" and before.centre_stone() is not None)
        (changed if had else added).append(phrase)
    if not added and not changed:
        return None
    sep = "، " if lang == "ar" else ", "
    if changed:
        return T.render("ack_updated", lang, items=sep.join([*changed, *added]))
    return T.render("ack_noted", lang, items=sep.join(added))


def _post(ctx: ToolContext, state: CaseState, body: str, kind: str) -> None:
    ctx.session.add(Outbox(case_id=state.case_id, channel="chat", kind=kind, language=state.language, body=body,
                           sent_at=ctx.now()))
    ctx.session.flush()


def last_outbox_id(ctx: ToolContext, case_id: str) -> int:
    row = ctx.session.query(Outbox.id).filter_by(case_id=case_id).order_by(Outbox.id.desc()).first()
    return row[0] if row else 0


def new_messages(ctx: ToolContext, case_id: str, after_id: int) -> list[Outbox]:
    ctx.session.flush()
    return (ctx.session.query(Outbox).filter(Outbox.case_id == case_id, Outbox.id > after_id)
            .order_by(Outbox.id).all())


def fallback_reply(ctx: ToolContext, state: CaseState) -> tuple[str, str]:
    """(body, kind) when nothing else was said: where the request really stands."""
    lang = _lang(state)
    if state.price_failure:
        return T.render("price_pending_again", lang), "status"
    if state.escalation:
        return T.render("handover_wait", lang), "help"
    if state.finished:
        return T.render("case_closed", lang), "status"
    if state.approval_requested and not state.sent:
        return T.render("awaiting_approval", lang), "status"
    if state.sent:
        return T.render("quote_already_shared", lang), "status"
    last_question = (ctx.session.query(Outbox).filter_by(case_id=state.case_id, kind="question")
                     .order_by(Outbox.id.desc()).first())
    if state.pending_fields and last_question is not None:
        return T.render("still_waiting_on", lang, question=strip_greeting(last_question.body)), "status"
    return T.render("noted_open", lang), "status"


def customer_numbers(spec: Spec | None) -> set[Decimal]:
    """The figures the customer themselves gave: karat, size, stone sizes and counts, budget."""
    if spec is None:
        return set()
    numbers: list = [spec.karat.value, spec.budget_aed.value, spec.size.value.number if spec.size.present else None]
    for stone in spec.stones.value or []:
        numbers += [stone.carat_each, stone.count]
    return {Decimal(str(n)) for n in numbers if n is not None}


def _numbers_are_the_customers_own(ctx: ToolContext, state: CaseState, text: str) -> bool:
    """The same number check as every other message: an acknowledgement may only repeat figures recorded from the customer."""
    result = check_text(text, customer_numbers(state.spec))
    ctx.session.add(NumberCheckLog(ts=ctx.now(), target="message", target_ref=state.case_id, ok=result.ok,
                                   mismatches_json=result.mismatches, missing_json=result.missing, excerpt=text[:500]))
    return result.ok


def finish_turn(ctx: ToolContext, state: CaseState, before: Spec | None, after_id: int) -> None:
    """Apply the contract to the messages this turn produced (called once, after the planner)."""
    lang = _lang(state)
    sent = new_messages(ctx, state.case_id, after_id)
    if not sent:
        body, kind = fallback_reply(ctx, state)
        _post(ctx, state, body, kind)
        sent = new_messages(ctx, state.case_id, after_id)
    if set(state.pending_fields) & set(_READS_BACK) or any(m.kind in ("quote", "reprice") for m in sent):
        return
    first = next((m for m in sent if m.body), None)
    if first is None:
        return
    ack = acknowledgement(before, state.spec, lang, ctx.settings.ask_below_confidence,
                          " ".join(m.body or "" for m in sent))
    if ack and _numbers_are_the_customers_own(ctx, state, ack):
        rest = first.body.removeprefix("Noted. ").removeprefix("تم التسجيل. ").removeprefix("تم. ")
        first.body = f"{ack} {rest}"
        ctx.session.flush()
