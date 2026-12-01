"""What the planner may do next, and the default order.

Code decides what is *legal* from the current state (so the LLM cannot skip approval, price before the
questions are answered, or send an unapproved quote). The LLM chooses among the legal moves; code
builds the tool arguments. When there is no LLM, or it errors or picks an illegal move, the first legal
move in PRIORITY order is taken.
"""
from __future__ import annotations

from decimal import Decimal

from . import stock_choice
from .state import CaseState

MAX_ASKS_PER_FIELD = 2
OPTIONAL_FIELDS = {"budget_aed"}

# Default order when several moves are legal.
PRIORITY = ["ask_customer", "get_gold_rate", "match_inventory", "confirm_details", "price_quote", "price_karats", "render_preview",
            "request_approval", "send_quote", "create_job_ticket", "watch_rate"]

WAIT_CUSTOMER, WAIT_JEWELLER, FINISH = "wait_customer", "wait_jeweller", "finish"


def asked_exclusions(state: CaseState) -> list[str]:
    out = [f for f, n in state.ask_attempts.items() if n >= MAX_ASKS_PER_FIELD]
    out += [f for f in OPTIONAL_FIELDS if state.ask_attempts.get(f, 0) >= 1]
    return out


def outstanding_questions(state: CaseState, ask_below: float) -> list[str]:
    if state.spec is None or state.defer_to_stock or state.stock_choice_first or state.chosen_sku:
        return []  # defer build questions until the stock path or exact stock choice is settled
    excl = set(asked_exclusions(state))
    qs = [f for f in state.spec.needs_question(ask_below) if f not in excl]
    if not qs and budget_due(state) and not exhausted_required(state, ask_below):
        return ["budget_aed"]
    return qs


def budget_due(state: CaseState) -> bool:
    """The one optional question. Never on the first turn and never next to a required question: it is asked once, on its
    own, after the required fields are settled, and only when the customer has already been answering questions (a request
    that arrives complete goes straight to a quote; the jeweller can still ask about budget)."""
    return (state.spec is not None and state.quote_id is None and not state.spec.budget_aed.present
            and state.ask_attempts.get("budget_aed", 0) == 0
            and any(n >= 1 for f, n in state.ask_attempts.items() if f != "budget_aed" and f not in stock_choice.STOCK_FIELDS))


def exhausted_required(state: CaseState, ask_below: float) -> list[str]:
    """Required fields still missing after the customer was asked the maximum number of times."""
    if state.spec is None:
        return []
    return [f for f in state.spec.needs_question(ask_below)
            if state.ask_attempts.get(f, 0) >= MAX_ASKS_PER_FIELD and state.spec.is_missing(f)]


def legal_actions(state: CaseState, ask_below: float, stock_choice_enabled: bool = False, confirm_enabled: bool = False) -> list[str]:
    """Legal next moves, in default priority order."""
    if state.finished:
        return []
    if state.pending_fields:
        return [WAIT_CUSTOMER]
    if state.spec is None:
        return []  # needs input from outside: extract_spec is run by the entry point, not chosen
    if state.escalation:
        return [WAIT_JEWELLER]

    qs = outstanding_questions(state, ask_below)
    if qs:
        return ["ask_customer"]
    if exhausted_required(state, ask_below) and not (state.defer_to_stock or state.stock_choice_first or state.chosen_sku):
        # (while stock is shown first, the gaps can wait)
        return [WAIT_JEWELLER]  # cannot proceed without a human: escalated by the loop

    if state.bundle_id:  # a custom + stock bundle is being decided: its own moves (planner/stock_choice.py)
        return stock_choice.bundle_moves(state)

    status = state.quote_status
    legal: list[str] = []
    pre_quote = state.quote_id is None or status == "superseded"
    if pre_quote:
        branch = stock_choice.pre_quote_moves(state, stock_choice_enabled)  # stock-or-custom question; None = the usual path
        if branch is not None:
            return branch
        if not state.rate_checked:
            legal.append("get_gold_rate")
        if not state.match_done:
            legal.append("match_inventory")
        if state.rate_checked and state.match_done and not state.price_failure:
            if confirm_enabled and not state.details_confirmed and state.confirm_attempts < 3 and not state.chosen_sku:
                legal.append("confirm_details")  # a custom quote is prepared only after the details were read back and agreed
            else:
                legal.append("price_karats" if state.spec.karat_options else "price_quote")
        if state.price_failure:
            legal.append(WAIT_JEWELLER)
            if state.defer_to_stock and not state.match_done:
                return ["match_inventory"]  # the pieces can be shown (unpriced) while the rate is still missing
    elif status == "draft":
        if not state.preview_done:
            legal.append("render_preview")
        if state.preview_done and not state.approval_requested:
            legal.append("request_approval")
        if state.approval_requested:
            legal.append(WAIT_JEWELLER)
    elif status == "pending_approval":
        if not state.preview_done:
            legal.append("render_preview")  # a late preview is harmless
        legal.append(WAIT_JEWELLER)
    elif status == "rejected":
        legal.append(FINISH)
    elif status == "approved":
        legal.append("send_quote")
    elif status == "sent":
        # the quote is with the customer: the rate is watched while they decide, and NOTHING is ordered until they accept it
        # (the workshop job, the stock reservation and "your order is confirmed" all follow the customer's own Accept)
        if not state.watching:
            legal.append("watch_rate")
        else:
            legal.append(FINISH)
    elif status == "accepted":
        if not state.ticketed:
            legal.append("create_job_ticket")
        else:
            legal.append(FINISH)
    if not legal:
        legal.append(FINISH)
    order = {n: i for i, n in enumerate([*PRIORITY, WAIT_CUSTOMER, WAIT_JEWELLER, FINISH])}
    return sorted(set(legal), key=lambda n: order.get(n, 99))


def build_args(tool: str, state: CaseState) -> dict:
    """Tool arguments are always built by code from state, never by the LLM."""
    spec = state.spec
    if tool in stock_choice.STOCK_TOOLS:
        return stock_choice.build_args(tool, state)
    if tool == "ask_customer":
        return {"spec": spec, "language": state.language, "case_id": state.case_id,
                "already_asked": asked_exclusions(state), "customer_said": state.last_customer_text,
                "recent_answered_topic": state.last_answered_topic,
                "photo_colour": state.photo_note_colour, "budget_ok": budget_due(state)}
    if tool == "get_gold_rate":
        return {"karat": spec.karat.value if spec and spec.karat.present else None}
    if tool == "match_inventory":
        return {"spec": spec}
    if tool == "confirm_details":
        return {"case_id": state.case_id, "spec": spec, "language": state.language, "customer_said": state.last_customer_text}
    if tool == "price_karats":
        return {"case_id": state.case_id, "spec": spec}
    if tool == "price_quote":
        sku = state.chosen_sku or (state.top_sku if state.top_reliable else None)
        return {"case_id": state.case_id, "spec": spec, "sku": sku,
                "confirmed_weight_g": Decimal(state.confirmed_weight_g) if state.confirmed_weight_g else None,
                "making_override_aed": Decimal(state.making_override_aed) if state.making_override_aed else None}
    if tool == "render_preview":
        return {"case_id": state.case_id, "spec": spec, "quote_id": state.quote_id}
    if tool in ("request_approval", "create_job_ticket", "watch_rate"):
        return {"quote_id": state.quote_id}
    if tool == "send_quote":
        return {"quote_id": state.quote_id, "language": state.language, "previous_quote_id": state.previous_quote_id,
                "customer_said": state.last_customer_text}
    raise KeyError(tool)


def state_summary(state: CaseState, legal: list[str], ask_below: float) -> dict:
    """What the LLM sees. Deliberately free of any amount or numeric id: it cannot echo what it never saw."""
    return {
        "have_spec": state.spec is not None,
        "missing_or_unsure_fields": outstanding_questions(state, ask_below),
        "rate_checked": state.rate_checked,
        "stock_matched": state.match_done,
        "reliable_stock_match": state.top_reliable,
        "quote_status": state.quote_status,
        "preview_attempted": state.preview_done,
        "approval_requested": state.approval_requested,
        "quote_sent": state.sent,
        "job_ticket_open": state.ticketed,
        "rate_watch_on": state.watching,
        "legal_next_moves": legal,
    }
