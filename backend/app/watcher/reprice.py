"""Gold-rate watcher, re-pricing, follow-up reminders and quote acceptance.

* A rate watch is created when a quote is sent (``watch_rate``). When the rate for the quote's karat has moved
  more than the watch's threshold (percent of the baseline) before the customer accepts, the quote is re-priced
  with the pricing engine into a NEW version and a customer update is drafted. The draft is a quote awaiting
  the jeweller's approval: nothing reaches the customer without it.
* Follow-up reminders become `due` with a drafted message for the jeweller to send or dismiss.
* Accepting a quote cancels its watches and reminders.
"""
from __future__ import annotations

from decimal import Decimal

from app.db.models import Case, Outbox, QuoteRow, RateWatch, Reminder
from app.messages import templates as T
from app.numcheck.check import check_text
from app.planner.loop import load_state, save_state
from app.pricing.types import PriceRequest, PricingError, Quote
from app.tools.core import ToolContext, next_id
from app.spec.schema import Spec
from app.tools.impl import apply_spec_notes, latest_rates, price_request_to_quote


def move_pct(baseline: Decimal, current: Decimal) -> Decimal:
    return abs(current - baseline) / baseline * 100


def check_rate_watches(ctx: ToolContext) -> list[dict]:
    """Re-price every watched quote whose karat rate moved past its threshold. Returns what was drafted."""
    out: list[dict] = []
    for w in ctx.session.query(RateWatch).filter(RateWatch.status == "active").all():
        cur = next(iter(latest_rates(ctx, w.karat)), None)
        if cur is None or cur.id == w.baseline_rate_id:
            continue
        pct = move_pct(w.baseline_rate, cur.rate_aed_per_g)
        if pct <= w.threshold_pct:
            continue
        old = ctx.session.get(QuoteRow, w.quote_id)
        if old is None or old.status not in ("sent", "approved"):
            w.status = "cancelled"  # accepted, rejected or already superseded: nothing to update
            continue
        case, state = load_state(ctx, old.case_id)
        if state.revises_quote_id == old.id:  # a revision is already being prepared: the stale offer is withdrawn, not re-priced
            old.status, w.status = "superseded", "cancelled"
            lang = state.language if state.language in T.TEMPLATES else "en"
            ctx.session.add(Outbox(case_id=old.case_id, channel="chat", kind="status", language=state.language,
                                   body=T.render("after_quote_earlier_withdrawn", lang, quote=old.id), sent_at=ctx.now()))
            ctx.session.flush()
            out.append({"quote_id": old.id, "withdrawn": "a revision is pending"})
            continue
        try:
            quote, notes = price_request_to_quote(ctx, PriceRequest.model_validate(old.request_json))
        except PricingError as e:
            out.append({"quote_id": old.id, "skipped": str(e)})
            continue
        now = ctx.now()
        old.status = "superseded"
        version = ctx.session.query(QuoteRow).filter(QuoteRow.case_id == old.case_id).count() + 1
        notes = apply_spec_notes(quote, Spec.model_validate(old.spec_json), notes) if old.spec_json else notes
        new = QuoteRow(
            id=next_id(ctx.session, QuoteRow, "Q", now), case_id=old.case_id, version=version, kind=quote.kind.value,
            status="pending_approval", quote_json=quote.model_dump(mode="json"), spec_json=old.spec_json,
            request_json=old.request_json, supersedes=old.id, preview_json=old.preview_json, created_at=now,
            flags_json=[*(f for f in (old.flags_json or []) if not f.startswith(("repriced", "over_budget", "may_exceed"))),
                        *notes, f"repriced:rate_moved_{pct:.2f}pct"])
        spec_budget = ((old.spec_json or {}).get("budget_aed") or {}).get("value")
        if spec_budget is not None:
            b = Decimal(str(spec_budget))
            if quote.total_low > b:
                new.flags_json.append("over_budget")
            elif quote.total_high > b:
                new.flags_json.append("may_exceed_budget")
        ctx.session.add(new)
        w.status = "triggered"
        case, state = load_state(ctx, old.case_id)
        state.previous_quote_id, state.quote_id, state.quote_status = old.id, new.id, "pending_approval"
        state.reset_for_new_quote()
        state.approval_requested, state.preview_done, state.waiting = True, True, "jeweller"
        save_state(ctx, case, state)
        ctx.session.flush()
        out.append({"quote_id": old.id, "new_quote_id": new.id, "karat": w.karat, "move_pct": f"{pct:.2f}",
                    "old_total_low": str(Quote.model_validate(old.quote_json).total_low),
                    "new_total_low": str(quote.total_low)})
    return out


def process_reminders(ctx: ToolContext) -> list[dict]:
    """Mark due follow-ups and draft their text. The jeweller sends or dismisses them."""
    now, out = ctx.now(), []
    for r in ctx.session.query(Reminder).filter(Reminder.status == "pending", Reminder.due_at <= now).all():
        q = ctx.session.get(QuoteRow, r.quote_id) if r.quote_id else None
        if q is None or q.status != "sent":  # accepted, superseded or rejected: no follow-up needed
            r.status = "cancelled"
            continue
        case = ctx.session.get(Case, r.case_id)
        from app.messages.speak import speak
        r.draft_body = speak(ctx, "follow_up", case.language if case else "en", ref=q.id,
                             purpose="a polite follow-up asking whether the customer has questions about their quote").text
        r.status = "due"
        out.append({"reminder_id": r.id, "quote_id": q.id})
    ctx.session.flush()
    return out


def send_reminder(ctx: ToolContext, reminder_id: int, user: str) -> str:
    from app.db.models import Outbox
    r = ctx.session.get(Reminder, reminder_id)
    if r is None or r.status != "due" or not r.draft_body:
        raise ValueError("That reminder is not waiting to be sent.")
    res = check_text(r.draft_body, [])  # a reminder carries no amounts at all
    if not res.ok:
        raise ValueError(f"Number check blocked the reminder: {res.mismatches}")
    case = ctx.session.get(Case, r.case_id)
    ctx.session.add(Outbox(case_id=r.case_id, quote_id=r.quote_id, channel="chat", kind="reminder",
                           language=case.language if case else "en", body=r.draft_body, sent_at=ctx.now()))
    r.status, r.done_at = "sent", ctx.now()
    ctx.session.flush()
    return r.draft_body


def _stop_chasing(ctx: ToolContext, quote_id: str) -> None:
    for w in ctx.session.query(RateWatch).filter_by(quote_id=quote_id, status="active"):
        w.status = "cancelled"
    for r in ctx.session.query(Reminder).filter(Reminder.quote_id == quote_id, Reminder.status.in_(["pending", "due"])):
        r.status = "cancelled"


def _accept_from_bundle(ctx: ToolContext, case, state, quote_id: str | None) -> QuoteRow:
    """Two options were sent (custom and stock): the customer accepts one, and the other is closed as not chosen."""
    from app.approval.bundle import quote_ids
    from app.db.models import QuoteBundle
    ids = list(quote_ids(ctx.session.get(QuoteBundle, state.bundle_id)).values())
    if quote_id is None:
        raise ValueError("Two options were sent to you: say which one you accept.")
    if quote_id not in state.bundle_approved or quote_id not in ids:
        raise ValueError(f"{quote_id} is not one of the options sent to you.")
    q = ctx.session.get(QuoteRow, quote_id)
    if q is None or q.status != "sent":
        raise ValueError("There is no sent quote to accept.")
    q.status = "accepted"
    for other in state.bundle_approved:
        if other != quote_id:
            row = ctx.session.get(QuoteRow, other)
            if row is not None and row.status == "sent":
                row.status = "superseded"  # not chosen
    for qid in ids:
        _stop_chasing(ctx, qid)
    state.quote_id, state.quote_status = q.id, "accepted"
    save_state(ctx, case, state)
    ctx.session.flush()
    return q


def accept_quote(ctx: ToolContext, case_id: str, quote_id: str | None = None) -> QuoteRow:
    """The customer accepts the quote they were sent: stop watching the rate and chasing them.
    ``quote_id`` is only needed when two options (a custom and a stock quote) were sent."""
    case, state = load_state(ctx, case_id)
    if state.bundle_id and state.bundle_stage == "sent":
        return _accept_from_bundle(ctx, case, state, quote_id)
    if state.revises_quote_id and quote_id in (None, state.revises_quote_id):
        from app.planner import after_quote
        earlier = ctx.session.get(QuoteRow, state.revises_quote_id)
        if earlier is not None and earlier.status == "sent":
            after_quote.withdraw_revision(ctx, state)  # they chose the quote in hand: the revision is no longer wanted
    if quote_id is not None and quote_id != state.quote_id:
        raise ValueError(f"{quote_id} is not the quote that was sent to you.")
    q = ctx.session.get(QuoteRow, state.quote_id) if state.quote_id else None
    if q is None or q.status != "sent":
        raise ValueError("There is no sent quote to accept.")
    q.status = "accepted"
    from app.planner.after_quote import SETTLED_BY_ACCEPTING
    if state.escalation in SETTLED_BY_ACCEPTING:
        state.escalation = None  # otherwise the case would wait for a person and the order would never be opened
    state.finished, state.outcome = False, None  # the case was resting after "sent"; accepting wakes it so the job can be opened
    for w in ctx.session.query(RateWatch).filter_by(quote_id=q.id, status="active"):
        w.status = "cancelled"
    for r in ctx.session.query(Reminder).filter(Reminder.quote_id == q.id, Reminder.status.in_(["pending", "due"])):
        r.status = "cancelled"
    state.quote_status = "accepted"
    save_state(ctx, case, state)
    ctx.session.flush()
    return q
