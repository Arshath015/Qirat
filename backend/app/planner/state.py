"""Working state of one case. Persisted as JSON on the case row so a case can pause (waiting for the
customer or the jeweller) and resume in a later request."""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.spec.schema import Spec


class MultiPieceOrder(BaseModel):
    count: int
    sizes: list[str]
    source_text: str


class ApprovalFollowupMessage(BaseModel):
    direction: Literal["in", "out"]
    body: str
    ts: datetime
    has_image: bool = False


class ApprovalFollowupThread(BaseModel):
    quote_id: str
    instruction: str
    started_at: datetime
    messages: list[ApprovalFollowupMessage] = Field(default_factory=list)
    completed_at: datetime | None = None
    outcome: Literal[
        "customer_confirmed", "customer_declined", "customer_requested_change", "jeweller_rejected",
    ] | None = None


class CaseState(BaseModel):
    case_id: str
    language: str = "en"
    image_path: str | None = None
    spec: Spec | None = None
    # conversation bookkeeping
    pending_fields: list[str] = Field(default_factory=list)  # asked, awaiting the customer's reply
    confirming: list[str] = Field(default_factory=list)  # of those, asked as a yes/no confirmation of a hedged value
    ask_attempts: dict[str, int] = Field(default_factory=dict)
    # progress flags
    rate_checked: bool = False
    rate_stale: bool = False
    match_done: bool = False
    top_sku: str | None = None
    top_reliable: bool = False
    photo_note_colour: str | None = None  # what we read from the photo, told to the customer with the next message
    last_customer_text: str | None = None  # the latest message, so replies can respond to it
    last_answered_topic: str | None = None
    last_answered_karats: list[int] = Field(default_factory=list)
    last_unanswered_question: str | None = None
    repeated_unanswered_question: bool = False
    last_question_outbox_id: int | None = None
    recent_questions: list[str] = Field(default_factory=list)
    suggestion: dict | None = None  # a budget-fitted centre-stone size awaiting the customer's answer
    budget_adjustment_pending: bool = False  # keep an over-budget design on hold until it is revised
    foreign_budget_currency_pending: bool = False
    budget_range_candidates: list[str] = Field(default_factory=list)
    target_weight_g: str | None = None  # customer-stated approximate target; never used as an exact pricing weight
    quote_id: str | None = None
    previous_quote_id: str | None = None  # set while a gold-rate re-price update awaits approval
    quote_status: str | None = None
    price_failure: str | None = None
    price_notice_sent: bool = False  # the customer was told the request is waiting on today's pricing
    turn_start_outbox_id: int = 0  # what this customer turn has said and changed so far (the reply contract, planner/reply.py)
    turn_start_spec: str | None = None
    revises_quote_id: str | None = None  # the sent quote a change is being priced against (planner/after_quote.py)
    tweak_options: list[str] = Field(default_factory=list)  # stone sizes offered when the customer asked for smaller / bigger
    reference_options: list[dict] = Field(default_factory=list)  # pieces shown while a quote or hand-over is already open
    budget_warning_fingerprint: str | None = None
    preview_done: bool = False
    approval_requested: bool = False
    sent: bool = False
    approval_followup_pending: bool = False
    approval_followup_quote_id: str | None = None
    approval_followup_instruction: str | None = None
    approval_followup_history: list[ApprovalFollowupThread] = Field(default_factory=list)
    ticketed: bool = False
    watching: bool = False
    # control
    waiting: Literal["customer", "jeweller"] | None = None
    escalation: str | None = None  # why a human has to step in
    finished: bool = False
    outcome: str | None = None  # completed | rejected | escalated
    steps: int = 0
    # stock-or-custom choice (see planner/stock_choice.py); all None/empty when the feature is off or there is nothing to offer
    # the customer asked to see the available pieces before answering the remaining questions ("show me what you have, I will
    # pick the size later"): the questions are skipped while stock is shown; cleared when there is nothing to show or they want custom
    defer_to_stock: bool = False
    # offer stock vs. custom before asking build details for a general, incomplete request
    stock_choice_first: bool = False
    # read-back before a custom quote (planner/confirm.py)
    details_confirmed: bool = False
    confirm_attempts: int = 0
    # out-of-scope / unclear messages (planner/guard.py)
    help_chips: bool = False  # show the "See stock pieces / Talk to the jeweller" choices with the current question
    unclear_streak: int = 0  # unreadable replies in a row
    advised: list[str] = Field(default_factory=list)  # questions (karat, colour) answered with "idk" and given advice once
    stock_offer_sets: list[list[dict]] = Field(default_factory=list)  # what each "closest pieces" message offered (the search can change)
    pick_to_confirm: str | None = None  # a stock piece the customer chose, read back to them before it goes to the jeweller
    pick_confirm_asks: int = 0
    pick_customization_note: str | None = None
    pick_disambiguation_number: int | None = None
    pick_disambiguation_asks: int = 0
    pick_requested_quantity: int | None = None
    pending_quantity_confirmation: int | None = None
    pending_quantity_confidence: float | None = None
    pending_multi_order: MultiPieceOrder | None = None
    photo_stone_reasks: int = 0
    stock_choice_number_asks: int = 0
    stock_refined: str | None = None  # "yellow gold": the customer changed the colour/karat while choosing; the stock was searched again
    stock_reasks: int = 0  # times an unclear reply to the stock question was explained and asked again (once)
    stock_reask_for: str | None = None  # "answer" | "pick_answer": the loop says the explanation, then clears this
    stock_step: str | None = None  # None | choose | answer | show | pick_answer | done  (the customer-facing steps)
    stock_choice: str | None = None  # stock | custom | both | skipped (the customer did not engage: the plain path runs)
    stock_options: list[dict] = Field(default_factory=list)  # the pieces offered: sku, names, exact price, score, photo path
    stock_option_queue: list[dict] = Field(default_factory=list)
    bundle_sku: str | None = None  # the stock piece picked when the customer wants both
    bundle_id: str | None = None  # set while a custom+stock bundle is being decided / chosen between
    bundle_stage: str | None = None  # priced | previewed | submitted | decided | sent | accepted
    bundle_approved: list[str] = Field(default_factory=list)  # quote ids the jeweller approved
    # the stock piece / weight / making the jeweller chose (kept across re-pricing)
    chosen_sku: str | None = None
    confirmed_weight_g: str | None = None
    making_override_aed: str | None = None

    def start_approval_followup(self, quote_id: str, instruction: str, message: str, sent_at: datetime) -> None:
        self.approval_followup_history.append(ApprovalFollowupThread(
            quote_id=quote_id,
            instruction=instruction,
            started_at=sent_at,
            messages=[ApprovalFollowupMessage(direction="out", body=message, ts=sent_at)],
        ))

    def record_approval_followup_message(
        self, direction: Literal["in", "out"], body: str, ts: datetime, *, has_image: bool = False,
    ) -> None:
        for thread in reversed(self.approval_followup_history):
            if thread.quote_id == self.approval_followup_quote_id and thread.completed_at is None:
                thread.messages.append(ApprovalFollowupMessage(
                    direction=direction, body=body, ts=ts, has_image=has_image,
                ))
                return

    def finish_approval_followup(
        self,
        quote_id: str,
        outcome: Literal["customer_confirmed", "customer_declined", "customer_requested_change", "jeweller_rejected"],
        completed_at: datetime,
    ) -> None:
        for thread in reversed(self.approval_followup_history):
            if thread.quote_id == quote_id and thread.completed_at is None:
                thread.completed_at = completed_at
                thread.outcome = outcome
                return

    def reset_for_new_quote(self) -> None:
        """A superseded quote needs a fresh approval round (jeweller edit, re-price)."""
        self.preview_done = self.approval_requested = self.sent = self.ticketed = self.watching = False
        self.waiting, self.finished, self.outcome = None, False, None
        self.approval_followup_pending = False
        self.approval_followup_quote_id = self.approval_followup_instruction = None
