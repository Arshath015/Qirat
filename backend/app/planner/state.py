"""Working state of one case. Persisted as JSON on the case row so a case can pause (waiting for the
customer or the jeweller) and resume in a later request."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from app.spec.schema import Spec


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
    suggestion: dict | None = None  # a budget-fitted centre-stone size awaiting the customer's answer
    quote_id: str | None = None
    previous_quote_id: str | None = None  # set while a gold-rate re-price update awaits approval
    quote_status: str | None = None
    price_failure: str | None = None
    preview_done: bool = False
    approval_requested: bool = False
    sent: bool = False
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
    stock_refined: str | None = None  # "yellow gold": the customer changed the colour/karat while choosing; the stock was searched again
    stock_reasks: int = 0  # times an unclear reply to the stock question was explained and asked again (once)
    stock_reask_for: str | None = None  # "answer" | "pick_answer": the loop says the explanation, then clears this
    stock_step: str | None = None  # None | choose | answer | show | pick_answer | done  (the customer-facing steps)
    stock_choice: str | None = None  # stock | custom | both | skipped (the customer did not engage: the plain path runs)
    stock_options: list[dict] = Field(default_factory=list)  # the pieces offered: sku, names, exact price, score, photo path
    bundle_sku: str | None = None  # the stock piece picked when the customer wants both
    bundle_id: str | None = None  # set while a custom+stock bundle is being decided / chosen between
    bundle_stage: str | None = None  # priced | previewed | submitted | decided | sent | accepted
    bundle_approved: list[str] = Field(default_factory=list)  # quote ids the jeweller approved
    # the stock piece / weight / making the jeweller chose (kept across re-pricing)
    chosen_sku: str | None = None
    confirmed_weight_g: str | None = None
    making_override_aed: str | None = None

    def reset_for_new_quote(self) -> None:
        """A superseded quote needs a fresh approval round (jeweller edit, re-price)."""
        self.preview_done = self.approval_requested = self.sent = self.ticketed = self.watching = False
        self.waiting, self.finished, self.outcome = None, False, None
