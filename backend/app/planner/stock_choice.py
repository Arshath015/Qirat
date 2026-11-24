"""The stock-or-custom choice: its own planner branch, kept apart from the single-quote path.

After stock matching, the customer is asked whether they want to see the stock options, a custom quote, or both. Three answers,
three outcomes:

  custom -> the usual single quote, priced as a custom piece (the stock match is not used)
  stock  -> the customer picks one of the offered pieces; that exact piece is priced (the same re-pricing path as the console's
            "Use this piece"), then the usual single-quote flow runs
  both   -> the customer picks a stock piece, then a custom quote AND that piece's exact quote are prepared as ONE bundle for
            one case; the jeweller decides them together and the customer receives whichever were approved

The branch only exists when ``stock_choice_enabled`` is on and there is something worth offering. If the customer does not engage
(an unrelated or unparseable reply), nothing changes: the plain single-quote path runs as it always did.

This module holds the pure policy (which moves are legal, how replies are read). It does not import the planner policy or loop, so
those two can call into it at a few well-marked points without a cycle.
"""
from __future__ import annotations

import re

from app.db.models import QuoteBundle, QuoteRow
from app.spec import rules

STOCK_TOOLS = {"offer_stock_choice", "show_stock_options", "price_bundle", "price_karats", "request_bundle_approval", "send_bundle"}
STOCK_FIELDS = {"stock_choice", "stock_pick", "pick_confirm"}  # pending_fields values owned by this branch (never read as spec fields)
_SOLD = ("approved", "sent", "accepted")


# ------------------------------------------------------------------ what is worth offering
def offerable(out, settings) -> list[dict]:
    """The stock pieces to show the customer, from the matcher's own scoring: priced exactly, similar enough, and not a different
    kind of piece or a different metal colour (a white-gold band is not an alternative to a rose-gold ring)."""
    status = {c.sku: {e.attribute: e.status for e in c.explanations} for c in out.match.candidates}
    options: list[dict] = []
    for c in out.candidates:
        st = status.get(c.sku, {})
        if c.total is None or c.match_score < settings.stock_choice_min_score:
            continue
        if "contradiction" in (st.get("piece_type"), st.get("colour")):
            continue
        options.append({"sku": c.sku, "name_en": c.name_en, "name_ar": c.name_ar, "total": str(c.total), "score": c.match_score,
                        "reliable": c.reliable, "reasons": list(c.reasons), "image_path": c.image_path})
        if len(options) >= settings.stock_choice_max_options:
            break
    return options


def _describe_options(ctx, state) -> None:
    """What each offered piece is (karat, colour, stones), so a customer can pick it by description: 'the one with the emerald', 'the 22K'."""
    from app.pricing.repo import load_price_book
    from app.pricing.types import RowType
    rows = load_price_book(ctx.session)
    rates = {r.id: r for r in rows if r.row_type is RowType.STONE_RATE}
    by_sku = {r.sku: r for r in rows if r.row_type is RowType.STOCK_PIECE}
    for o in state.stock_options:
        p = by_sku.get(o["sku"])
        if p is not None:
            o["karat"], o["colour"] = p.karat, p.colour
            o["stones"] = sorted({(rates[s.stone_rate_id].stone_type or "") for s in p.stones if s.stone_rate_id in rates} - {""})


def on_match(ctx, state, out) -> None:
    """Right after match_inventory: decide whether there is a choice to put to the customer."""
    if not ctx.settings.stock_choice_enabled or state.stock_step is not None or state.quote_id:
        return
    state.stock_options = offerable(out, ctx.settings)
    _describe_options(ctx, state)
    if state.stock_options:
        state.stock_refined = None
    if state.stock_options and state.defer_to_stock:
        state.stock_choice, state.stock_step = "stock", "show"  # they already said they want to see the pieces: do not ask again
    elif state.stock_options:
        state.stock_step = "choose"
    else:
        state.stock_step = "done"
        if state.stock_refined:  # they asked for another colour/karat and nothing like it is in stock: say so, then the custom path
            from app.db.models import Outbox
            from app.messages import templates as T
            lang = state.language if state.language in T.TEMPLATES else "en"
            ctx.session.add(Outbox(case_id=state.case_id, channel="chat", kind="help", language=state.language, sent_at=ctx.now(),
                                   body=T.render("stock_none_after_change", lang, change=state.stock_refined)))
            state.stock_refined = None
        if state.defer_to_stock:  # nothing to show: the remaining questions are needed after all, and each may be asked once more
            state.defer_to_stock = False
            state.ask_attempts = {f: min(n, 1) for f, n in state.ask_attempts.items()}


# ------------------------------------------------------------------ legal moves
def pre_quote_moves(state, enabled: bool) -> list[str] | None:
    """Replaces the usual 'price it now' moves while the choice is being made. None = not in this branch."""
    if (not enabled or not state.match_done or state.stock_step in (None, "done") or state.price_failure
            or state.escalation):
        return None
    if not state.rate_checked:
        return ["get_gold_rate"]  # every price needs today's rate first
    return {"choose": ["offer_stock_choice"], "show": ["show_stock_options"], "bundle": ["price_bundle"],
            "answer": ["wait_customer"], "pick_answer": ["wait_customer"]}[state.stock_step]


def bundle_moves(state) -> list[str]:
    stage = state.bundle_stage
    if stage == "priced":
        return ["render_preview"]
    if stage == "previewed":
        return ["request_bundle_approval"]
    if stage == "submitted":
        return ["wait_jeweller"]
    if stage == "decided":
        return ["send_bundle"] if state.bundle_approved else ["finish"]
    if stage == "sent":
        return ["wait_customer"]  # both options were sent: the customer accepts one
    if stage == "accepted":
        return ["create_job_ticket"]
    return ["wait_jeweller"]


def build_args(tool: str, state) -> dict:
    if tool in ("offer_stock_choice", "show_stock_options"):
        return {"case_id": state.case_id, "language": state.language, "customer_said": state.last_customer_text}
    if tool == "price_bundle":
        return {"case_id": state.case_id, "spec": state.spec, "sku": state.bundle_sku}
    if tool == "price_karats":
        return {"case_id": state.case_id, "spec": state.spec}
    if tool == "request_bundle_approval":
        return {"bundle_id": state.bundle_id, "language": state.language}
    if tool == "send_bundle":
        return {"bundle_id": state.bundle_id, "language": state.language, "customer_said": state.last_customer_text}
    raise KeyError(tool)


# ------------------------------------------------------------------ what a tool result changes
def apply(state, name: str, out) -> None:
    if name == "offer_stock_choice":
        state.pending_fields, state.stock_step = ["stock_choice"], "answer"
        state.ask_attempts["stock_choice"] = state.ask_attempts.get("stock_choice", 0) + 1
    elif name == "show_stock_options":
        state.stock_offer_sets.append([dict(o) for o in state.stock_options])  # this message keeps ITS pieces if the search changes later
        state.pending_fields, state.stock_step = ["stock_pick"], "pick_answer"
        state.ask_attempts["stock_pick"] = state.ask_attempts.get("stock_pick", 0) + 1
    elif name in ("price_bundle", "price_karats"):
        if out.status == "ok":
            state.bundle_id, state.bundle_stage, state.stock_step = out.bundle_id, "priced", "done"
            state.quote_id, state.quote_status, state.price_failure = out.custom_quote_id, "draft", None
            state.preview_done = state.approval_requested = False
        else:
            state.price_failure = out.error or "Could not price the custom and stock options."
    elif name == "request_bundle_approval":
        state.bundle_stage, state.approval_requested, state.quote_status = "submitted", True, "pending_approval"
    elif name == "send_bundle":
        if not out.sent:
            state.escalation = "number_check_blocked"
            return
        state.sent, state.quote_id, state.quote_status = True, out.sent[0], "sent"
        if len(out.sent) == 1:
            detach(state)  # one option approved: from here it is an ordinary sent quote (ticket, rate watch, re-pricing)
        else:
            state.bundle_stage = "sent"


def after_tool(state, name: str) -> None:
    """Steps that existing tools take part in while a bundle is open."""
    if state.bundle_id and name == "render_preview" and state.bundle_stage == "priced":
        state.bundle_stage = "previewed"
    elif state.bundle_id and name == "create_job_ticket" and state.bundle_stage == "accepted":
        detach(state)


def detach(state) -> None:
    state.bundle_id, state.bundle_stage = None, None


def refresh_bundle(ctx, state) -> None:
    """Pick up the jeweller's decision and the customer's acceptance from the database."""
    if not state.bundle_id:
        return
    b = ctx.session.get(QuoteBundle, state.bundle_id)
    if b is None:
        return
    rows = {qid: ctx.session.get(QuoteRow, qid) for qid in (b.custom_quote_id, b.stock_quote_id)}
    if state.bundle_stage == "submitted" and b.status == "decided":
        state.bundle_approved = [q for q, r in rows.items() if r is not None and r.status in _SOLD]
        state.bundle_stage = "decided"
        state.quote_id = state.bundle_approved[0] if state.bundle_approved else b.custom_quote_id
    if state.bundle_stage == "sent":
        accepted = [q for q in state.bundle_approved if rows[q] is not None and rows[q].status == "accepted"]
        if accepted:
            state.bundle_stage, state.quote_id = "accepted", accepted[0]


# ------------------------------------------------------------------ reading the customer's answers
_STOCK = re.compile(r"stock|similar|ready|available|options|existing|catalog|مخزون|جاهز|متوفر|مشابه|خيارات")
_CUSTOM = re.compile(r"custom|exact spec|exactly|bespoke|tailor|made to|مخصص|حسب الطلب|تصنيع|تفصيل|مواصفات")
_BOTH = re.compile(r"\bboth\b|the two\b|all of|\beither\b|الاثنين|الاثنان|كلاهما|كليهما|معا")
_NONE = re.compile(r"\bnone\b|\bneither\b|لا شيء|ولا واحد|\bnot these\b")


def parse_choice(text: str) -> str | None:
    """'stock', 'custom' or 'both' from a reply to the three-way question (a chip or free words); None = not an answer."""
    t = rules.prepare(text)
    stock, custom, both = bool(_STOCK.search(t)), bool(_CUSTOM.search(t)), bool(_BOTH.search(t))
    if not custom and re.search(r"\b(?:show|see|view|look|browse|display)\b|let me see|what you have|وريني|اعرض|ورني", t):
        stock = True  # "yes, show me please": they want to see the pieces
    if both or (stock and custom):
        return "both"
    if custom:
        return "custom"
    if stock:
        return "stock"
    return None


_SEE_STOCK = re.compile(
    r"\b(?:show|see|view|browse|look at)\b[^.?!]*\b(?:available|in stock|stock|options?|pieces?|ones?|what you(?:'ve| have)(?: got)?)\b"
    r"|\bwhat (?:do )?you (?:have|got)\b|\bavailable (?:one|ones|piece|pieces|option|options)\b|\bboth (?:the )?options?\b|\blet me see\b"
    r"|\b(?:check|see|know|compare)\b[^.?!]*\bprices?\b|\bprices? (?:first|before)\b"
    r"|اعرض|ورين|وريني|المتوفر|المتاح")


_ANY_STOCK = re.compile(
    r"\b(?:any|some|other|more|what|which)\s+(?:options?|pieces?|ones?|designs?|rings?|models?|collection|stock)\b"
    r"|\b(?:options?|pieces?|ones?|designs?|rings?|stock)\s+(?:available|in stock|ready|you have)\b"
    r"|\bavailable\b|\bin stock\b|\bready.?made\b|\bready to (?:buy|take|go)\b"
    r"|\b(?:do )?you (?:have|got|sell|carry) (?:any|some|anything|something|similar|one)\b"
    r"|\bcatalog(?:ue)?\b|\bwhat(?:'s| is) available\b|هل عندكم|هل لديكم|عندكم|متوفر|المتاح")


def asks_what_exists(text: str) -> bool:
    """'well you have any options available?': a question about what the shop already has. Numbers in it ("anything with 3 or 4 carat")
    make it an answer to the stone-size question instead, and words about a custom piece cancel it."""
    t = rules.prepare(text)
    return bool(_ANY_STOCK.search(t)) and not re.search(r"\d", t) and not _CUSTOM.search(t)


def wants_stock_first(text: str) -> bool:
    """'just show me the available ones, I will pick the size later': they want to see stock before answering more questions.
    Words about a custom piece cancel it (that is the custom path)."""
    t = rules.prepare(text)
    return (bool(_SEE_STOCK.search(t)) and not _CUSTOM.search(t)) or asks_what_exists(text)


_ORDINALS = [r"\bfirst\b|\b1st\b|الاول", r"\bsecond\b|\b2nd\b|الثاني", r"\bthird\b|\b3rd\b|الثالث"]


def parse_pick(text: str, options: list[dict]) -> str | None:
    """The SKU the customer picked, 'custom' when they want none of the pieces, or None when the reply is not an answer."""
    t = rules.prepare(text)
    if _NONE.search(t) and not any(_name_in(o, t) for o in options):
        return "custom"
    named = [(len(n), o["sku"]) for o in options for n in _names(o) if n and n in t]
    if named:
        return max(named)[1]
    m = re.search(r"sku[- ]?(\d+)", t)
    if m:
        hit = next((o["sku"] for o in options if o["sku"].lower().endswith(m.group(1))), None)
        if hit:
            return hit
    for i, pat in enumerate(_ORDINALS):
        if i < len(options) and re.search(pat, t):
            return options[i]["sku"]
    m = re.fullmatch(r"\D*([1-9])\D*", t.strip())
    if m and int(m.group(1)) <= len(options):
        return options[int(m.group(1)) - 1]["sku"]
    priced = [(float(o["total"]), o["sku"]) for o in options if o.get("total") not in (None, "")]
    if priced and re.search(r"\b(?:cheapest|cheaper one|lowest|least expensive|most affordable)\b", t):
        return min(priced)[1]
    if priced and re.search(r"\b(?:most expensive|priciest|highest price|dearest)\b", t):
        return max(priced)[1]
    # a description: 'the one with the emerald', 'the 22k one', 'the white gold one'; it must single out exactly one piece
    wanted = {"karat": {int(m) for m in re.findall(r"(\d{1,2})\s*k\b", t)},
              "colour": {c for c in ("yellow", "white", "rose") if re.search(rf"\b{c}\b", t)},
              "stone": {s for s in ("diamond", "ruby", "sapphire", "emerald", "pearl") if s in t}}
    if any(wanted.values()):
        def score(o):
            return ((o.get("karat") in wanted["karat"]) + (o.get("colour") in wanted["colour"])
                    + len(wanted["stone"] & set(o.get("stones") or [])))
        scores = sorted(((score(o), o["sku"]) for o in options), reverse=True)
        if scores and scores[0][0] > 0 and (len(scores) == 1 or scores[0][0] > scores[1][0]):
            return scores[0][1]
    return None


def _names(o: dict) -> list[str]:
    return [rules.prepare(o[k]) for k in ("name_en", "name_ar") if o.get(k)]


def _name_in(o: dict, t: str) -> bool:
    return any(n and n in t for n in _names(o))


_QUESTION = re.compile(r"\?|^(?:what|which|how|why|can you explain|explain)\b|\b(?:difference|more options|other options|anything else|something else|what else)\b")


def is_bare_ack(text: str) -> bool:
    """'yes', 'ok', 'sure please': agreement with an either-or question, which says nothing about WHICH one."""
    return rules.prepare(text or "").strip(" .!,؟?،") in ("yes", "yeah", "yep", "ok", "okay", "sure", "please", "yes please", "sure please", "fine", "نعم", "تمام", "حسنا")


def looks_like_a_question(text: str) -> bool:
    return bool(_QUESTION.search(rules.prepare(text or "").strip()))


def handle_reply(state, text: str, *, has_image: bool = False) -> bool:
    """Read a reply while the customer is being asked. True = it was an answer to the choice (nothing else to read in it).
    False = it was not, so the plain single-quote path carries on exactly as before (and the text is read as usual)."""
    step = state.stock_step
    if step not in ("answer", "pick_answer"):
        return False
    state.pending_fields, state.confirming = [], []
    if has_image:
        answer = None
    elif step == "answer":
        answer = parse_choice(text)
    else:
        answer = parse_pick(text, state.stock_options)
    if answer is None and not has_image and state.stock_reasks < 1 and (looks_like_a_question(text) or (step == "answer" and is_bare_ack(text))):
        # "what is the difference?", "show me more options": explain once and ask again, instead of quietly taking the custom path
        state.stock_reasks += 1
        state.stock_reask_for = step
        state.pending_fields = ["stock_pick" if step == "pick_answer" else "stock_choice"]
        return True
    if answer is None:  # not engaged: the default path
        state.stock_choice, state.stock_step, state.defer_to_stock = "skipped", "done", False
        return False
    if answer == "both" and state.spec is not None and state.spec.karat_options:
        answer = "custom"  # the comparison asked for is between karats; it is priced as a custom piece in each
    if step == "answer":
        state.stock_choice = answer
        if answer == "custom":
            force_custom(state)
            state.stock_step = "done"
        else:
            state.stock_step = "show"
        return True
    if answer == "custom":  # "none of these": they want the custom quote
        state.stock_choice = "custom"
        force_custom(state)
        state.stock_step = "done"
    elif state.stock_choice == "both":
        state.bundle_sku, state.stock_step = answer, "bundle"
    else:
        state.chosen_sku, state.stock_step = answer, "done"  # the exact piece is priced by the usual flow
    return True


def force_custom(state) -> None:
    """The customer asked for the custom quote: price the piece as a custom one even if a stock piece matched well."""
    state.chosen_sku, state.top_reliable, state.defer_to_stock = None, False, False
