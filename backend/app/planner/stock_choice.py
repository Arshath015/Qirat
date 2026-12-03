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
from decimal import Decimal

from app.db.models import QuoteBundle, QuoteRow
from app.spec import rules
from app.spec.schema import CONF_STATED, Source

from . import intent

STOCK_TOOLS = {"offer_stock_choice", "show_stock_options", "price_bundle", "price_karats", "request_bundle_approval", "send_bundle"}
STOCK_FIELDS = {"stock_choice", "stock_pick", "pick_confirm"}  # pending_fields values owned by this branch (never read as spec fields)
_SOLD = ("approved", "sent", "accepted")


def option_page_size(settings, *, browsing: bool = False) -> int:
    limit = settings.stock_browse_page_size if browsing else settings.stock_choice_max_options
    return max(1, limit)


def _browse_preference_score(candidate, spec) -> float | None:
    """Score only attributes the customer has specified, so unknown dimensions cannot outrank their preferences."""
    preferred = {"karat": spec.karat.present, "colour": spec.colour.present}
    centre = spec.centre_stone()
    preferred["stone_type"] = bool(centre and centre.type not in ("", "unknown"))
    preferred["stone_carat"] = bool(centre and centre.carat_each is not None)
    preferred["setting"] = spec.style_notes.present
    explanations = [
        explanation for explanation in candidate.explanations
        if preferred.get(explanation.attribute, False)
    ]
    weight = sum(explanation.weight for explanation in explanations)
    if weight == 0:
        return None
    return sum(explanation.weight * explanation.score for explanation in explanations) / weight


# ------------------------------------------------------------------ what is worth offering
_OWN_WORDS = (Source.TEXT, Source.CUSTOMER_ANSWER, Source.CUSTOMER_MODIFICATION)
# the customer widening the search themselves: the stated karat and colour are then a preference again
_BROADEN = re.compile(
    r"\b(?:any|other|another|different|all)\s+(?:gold\s+)?(?:colou?rs?|karats?|designs?|options?|pieces?|styles?)\b|"
    r"\b(?:anything|everything|whole collection|full collection|entire collection|open to|flexible|similar)\b|"
    r"اي لون|الوان اخرى|لون اخر|عيار اخر|كل القطع|كل المجموعة|اي شيء|مشابه")
_VAGUE_BROWSE = re.compile(r"\b(?:collections?|catalog(?:ue)?|designs)\b|مجموع|تصاميم")  # "show me your designs"


def stated_karat_and_colour(spec, message: str = "") -> tuple[str, str] | None:
    """(karat, colour) when the customer stated BOTH in their own words and has not widened the search: results are then
    filtered to them. Anything less (one of the two, a hedge, a soft preference, a reading from a photo or a model's inference,
    "show me other colours", a look at the collection that names neither) only ranks."""
    t = rules.prepare(message or "")
    if spec is None or spec.karat_candidates or spec.karat_options or _BROADEN.search(t):
        return None
    if _VAGUE_BROWSE.search(t) and not (rules.extract_karats(t) and rules.colour_mentions(t)):
        return None
    for attr in (spec.karat, spec.colour):
        if not attr.present or attr.hedged or attr.confidence < CONF_STATED or attr.source not in _OWN_WORDS:
            return None
    if spec.colour.value in spec.soft_colour_preferences:
        return None
    return str(spec.karat.value), str(spec.colour.value)


def _is_exactly(candidate, wanted: tuple[str, str]) -> bool:
    has = {e.attribute: str(e.stock) for e in candidate.explanations}
    return (has.get("karat"), has.get("colour")) == wanted


def offerable(out, settings, *, allow_below_threshold: bool = False, browsing: bool = False,
              spec=None, message: str = "") -> list[dict]:
    """Rank matches. A karat and colour the customer stated outright filter the pieces; otherwise browsing treats non-piece
    attributes as preferences, not eligibility filters. When no offerable piece has both, the closest are shown (and said to be)."""
    status = {c.sku: {e.attribute: e.status for e in c.explanations} for c in out.match.candidates}
    priced = {c.sku: c for c in out.candidates}

    def can_offer(candidate) -> bool:
        result = priced.get(candidate.sku)
        if result is None or result.total is None and not (browsing and result.price_pending):
            return False
        if not allow_below_threshold and candidate.match_score < settings.stock_choice_min_score:
            return False
        current = status.get(candidate.sku, {})
        if current.get("piece_type") == "contradiction":
            return False
        stone = next((explanation for explanation in candidate.explanations
                      if explanation.attribute == "stone_type"), None)
        if stone and stone.wanted not in ("None", "") and stone.status in ("missing_data", "contradiction"):
            return False
        if not browsing and current.get("colour") == "contradiction":
            return False
        if (spec is not None and spec.budget_aed.present and result.total is not None
                and result.total > spec.budget_aed.value):
            return False
        return True

    if browsing:
        wants_centre = bool(spec is not None and spec.centre_stone() is not None)

        def stones_along_band(candidate) -> bool:
            """Asked for a ring with a stone: pieces built around one stone are shown before bands set all along."""
            return wants_centre and any(e.attribute == "setting" and e.stock == "channel" for e in candidate.explanations)

        def browse_key(candidate):
            preference_score = _browse_preference_score(candidate, spec) if spec is not None else None
            return (stones_along_band(candidate), -(preference_score if preference_score is not None else candidate.match_score),
                    bool(candidate.reasons), -candidate.match_score, candidate.sku)

        ranked = sorted(
            out.match.candidates,
            key=browse_key,
        )
        colour_by_sku = {
            candidate.sku: next(
                (explanation.stock for explanation in candidate.explanations
                 if explanation.attribute == "colour"),
                None,
            )
            for candidate in ranked
        }
        preferred_colour = spec.colour.value if spec is not None and spec.colour.present else None
        preferred = next(
            (candidate for candidate in ranked
             if preferred_colour and colour_by_sku[candidate.sku] == preferred_colour and can_offer(candidate)),
            None,
        )
        diverse = [preferred] if preferred is not None else []
        seen_colours = set()
        if preferred is not None:
            seen_colours.add(preferred_colour)
        for candidate in ranked:
            if not can_offer(candidate) or stones_along_band(candidate):
                continue
            colour = colour_by_sku[candidate.sku]
            if colour and colour not in seen_colours:
                diverse.append(candidate)
                seen_colours.add(colour)
        diverse_skus = {candidate.sku for candidate in diverse}
        ranked = diverse + [candidate for candidate in ranked if candidate.sku not in diverse_skus]
    else:
        ranked = sorted(out.match.candidates, key=lambda c: (bool(c.reasons), -c.match_score, c.sku))
    wanted = stated_karat_and_colour(spec, message)
    if wanted:
        exact = [c for c in ranked if _is_exactly(c, wanted) and can_offer(c)]
        ranked = exact or ranked
    options: list[dict] = []
    for candidate in ranked:
        if not can_offer(candidate):
            continue
        c = priced.get(candidate.sku)
        if c is None:
            continue
        options.append({"sku": c.sku, "name_en": c.name_en, "name_ar": c.name_ar, "total": None if c.total is None else str(c.total), "score": c.match_score,
                        "reliable": c.reliable, "reasons": list(c.reasons), "image_path": c.image_path})
    return options


def _describe_options(ctx, state) -> None:
    """What each offered piece is (karat, colour, stones), so a customer can pick it by description: 'the one with the emerald', 'the 22K'."""
    from app.pricing.repo import load_price_book
    from app.pricing.types import RowType
    rows = load_price_book(ctx.session)
    rates = {r.id: r for r in rows if r.row_type is RowType.STONE_RATE}
    by_sku = {r.sku: r for r in rows if r.row_type is RowType.STOCK_PIECE}
    for o in [*state.stock_options, *state.stock_option_queue]:
        p = by_sku.get(o["sku"])
        if p is not None:
            o["karat"], o["colour"] = p.karat, p.colour
            o["stones"] = sorted({(rates[s.stone_rate_id].stone_type or "") for s in p.stones if s.stone_rate_id in rates} - {""})


def on_match(ctx, state, out) -> None:
    """Right after match_inventory: decide whether there is a choice to put to the customer."""
    if (not ctx.settings.stock_choice_enabled or state.stock_step is not None
            or state.quote_id and not state.defer_to_stock):
        return
    browsing = state.defer_to_stock
    centre = state.spec.centre_stone() if state.spec else None
    has_requested_stones = bool(centre is not None or state.spec and state.spec.claimed_side_stones())
    impossible_24k_setting = bool(not browsing and state.spec and state.spec.karat.value == 24 and has_requested_stones)
    options = [] if impossible_24k_setting else offerable(
        out, ctx.settings, allow_below_threshold=browsing, browsing=browsing, spec=state.spec,
        message=state.last_customer_text or "",
    )
    if not options and state.stock_choice_first and not browsing and not impossible_24k_setting:
        options = offerable(out, ctx.settings, allow_below_threshold=True, spec=None)
    budget = state.spec.budget_aed.value if state.spec and state.spec.budget_aed.present else None
    if budget is not None:
        within_budget = [option for option in options
                         if option["total"] is None or Decimal(option["total"]) <= budget]
        if options and not within_budget:
            from app.db.models import Outbox
            from app.messages import templates as T
            lang = state.language if state.language in T.TEMPLATES else "en"
            ctx.session.add(Outbox(case_id=state.case_id, channel="chat", kind="help", language=state.language,
                                   sent_at=ctx.now(), body=T.render("stock_none_under_budget", lang)))
        options = within_budget
    page_size = option_page_size(ctx.settings, browsing=browsing)
    state.stock_options, state.stock_option_queue = options[:page_size], options[page_size:]
    _describe_options(ctx, state)
    if state.stock_options:
        state.stock_refined = None
    if state.stock_options and state.defer_to_stock:
        state.stock_choice, state.stock_step = "stock", "show"  # they already said they want to see the pieces: do not ask again
    elif state.stock_options:
        state.stock_step = "choose"
    else:
        state.stock_step = "done"
        if (state.stock_choice_first and not browsing and not state.stock_refined
                and not any(c.price_pending for c in out.candidates)):
            from app.db.models import Outbox
            from app.messages import templates as T
            lang = state.language if state.language in T.TEMPLATES else "en"
            ctx.session.add(Outbox(
                case_id=state.case_id, channel="chat", kind="help", language=state.language,
                sent_at=ctx.now(), body=T.render("stock_none_for_choice", lang),
            ))
        state.stock_choice_first = False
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
    if (not enabled or not state.match_done or state.stock_step in (None, "done") or state.escalation
            or state.price_failure and not state.defer_to_stock):  # browsing is allowed without today's rate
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
        return {
            "case_id": state.case_id,
            "language": state.language,
            "customer_said": state.last_customer_text,
            "more_available": bool(state.stock_option_queue) if tool == "show_stock_options" else False,
            "browsing": state.defer_to_stock and tool == "show_stock_options",
            "spec": state.spec,
            "stock_options": state.stock_options,
            "target_weight_g": state.target_weight_g,
        }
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
_NOT_CUSTOM = re.compile(r"\b(?:instead of|rather than|not|no|don'?t want|do not want|without|forget)\s+(?:a\s+|the\s+|any\s+|going\s+)?"
                         r"(?:custom|bespoke|tailor\w*|made[- ]to[- ]order)(?:[- ]made)?(?:\s+(?:one|piece|quote|design))?"
                         r"|(?:لا اريد|ما ابي|مو|بدون|بدل)\s+(?:ال)?(?:تفصيل|مخصص)")


def parse_choice(text: str) -> str | None:
    """'stock', 'custom' or 'both' from a reply to the three-way question (a chip or free words); None = not an answer."""
    t = rules.prepare(text)
    refused = _NOT_CUSTOM.search(t)
    if refused:
        t = _NOT_CUSTOM.sub(" ", t)
    stock, custom, both = bool(_STOCK.search(t)), bool(_CUSTOM.search(t)), bool(_BOTH.search(t))
    if refused and not custom and intent.wants_to_browse(text):
        stock = True
    if not custom and re.search(r"\b(?:show|see|view|look|browse|display)\b|let me see|what you have|وريني|اعرض|ورني", t):
        stock = True  # "yes, show me please": they want to see the pieces
    if both or (stock and custom):
        return "both"
    if custom:
        return "custom"
    if stock:
        return "stock"
    return None


def is_collection_browse_request(text: str) -> bool:
    """A request to see available designs, rather than a question about a product detail (see planner/intent.py)."""
    return intent.wants_to_browse(text)


def is_inventory_request(text: str) -> bool:
    """Recognize collection browsing or an explicit request to check inventory availability."""
    t = rules.prepare(text or "")
    if is_collection_browse_request(t):
        return True
    availability = re.search(
        r"\b(?:do you have|do you do|is there|are there|anything other than|what else do you have)\b",
        t,
    )
    alternative = re.search(
        r"\b(?:instead|alternative|alternatives|other than|anything else|available|in stock)\b|"
        r"\b(?:sapphires?|rub(?:y|ies)|emeralds?|pearls?|moissanite|platinum|silver|"
        r"rings?|bracelets?|bangles?|necklaces?|chains?|earrings?)\b",
        t,
    )
    if availability and alternative:
        return True
    return bool(
        re.search(r"(?:أحب|أريد|اريد|اعرض|أعرض|شاهد|استعرض)", t)
        and re.search(r"(?:أرى|اشاهد|المجموع(?:ة|ه|ات)|القطع المتوفرة)", t)
    )


def is_product_availability_request(text: str) -> bool:
    t = rules.prepare(text or "")
    return bool(
        re.search(r"\b(?:do you have|is there|are there|have you got)\b", t)
        and re.search(
            r"\b(?:rings?|bracelets?|bangles?|necklaces?|chains?|earrings?|jewellery|jewelry)\b",
            t,
        )
    )


def is_availability_question(text: str) -> bool:
    t = rules.prepare(text or "")
    return bool(re.search(
        r"\b(?:do you have|do you do|is there|are there|anything other than|what else do you have)\b",
        t,
    ))


def is_custom_switch_request(text: str) -> bool:
    prepared = rules.prepare(text)
    asks_for_custom = re.search(r"\b(?:custom|bespoke)\s+(?:estimate|quote|piece|design)\b", prepared)
    asks_to_switch = re.search(r"\b(?:back|instead|switch|rather|use|return)\b", prepared)
    return bool(asks_for_custom and asks_to_switch)


_ORDINALS = [r"(?:\bfirst\b|\b1st\b|الاول)", r"(?:\bsecond\b|\b2nd\b|الثاني)",
             r"(?:\bthird\b|\b3rd\b|الثالث)"]
_ORDINAL_REFERENCE = r"(?:one|option|piece|item|design|ring|خيار|قطعة|واحد)"
_CARDINALS = {**rules.NUMBER_WORDS, "واحد": 1, "واحده": 1, "اثنين": 2, "اثنان": 2,
              "اثنتين": 2, "اثنتان": 2, "ثلاث": 3, "ثلاثه": 3, "اربعه": 4}
_CARDINAL_TOKEN = r"(?:\d+|" + "|".join(re.escape(x) for x in sorted(_CARDINALS, key=len, reverse=True)) + r")"
_CARDINAL = re.compile(r"(?<![\w.])(" + _CARDINAL_TOKEN + r")(?![\w.])", re.I)
_VAGUE_QUANTITY = re.compile(
    rf"\b({_CARDINAL_TOKEN})\s+of\s+(?:them|'em|em|it|these|those|us)\b", re.I)


def _number_value(token: str) -> int | None:
    return int(token) if token.isdigit() else _CARDINALS.get(token.lower())


def requested_quantity(text: str) -> int | None:
    """An explicit count of pieces, distinct from a number that might mean an option index."""
    t = rules.prepare(text)
    patterns = (
        rf"\b(?:quantity|qty|count|عدد)\s*(?:of|is|:)?\s*({_CARDINAL_TOKEN})\b",
        rf"\b({_CARDINAL_TOKEN})\s*(?:(?:complete|full|entire)\s+)?"
        rf"(?:pieces?|units?|items?|pcs?|rings?|necklaces?|bracelets?|bangles?|pendants?|earrings?|قطعه|قطع|حبات?)\b",
        rf"\b({_CARDINAL_TOKEN})\s+of\s+(?:the|this|that|these|those|current|same|my|first|second|third)\b",
    )
    for pattern in patterns:
        match = re.search(pattern, t, re.I)
        if match:
            return _number_value(match.group(1))
    if re.search(r"\b(?:قطعتين|قطعتان)\b", t):
        return 2
    return None


def quantity_interpretation(text: str) -> tuple[int, float] | None:
    """Return a piece count and a conservative confidence for its referent."""
    vague = _VAGUE_QUANTITY.search(rules.prepare(text))
    if vague:
        count = _number_value(vague.group(1))
        return (count, 0.65) if count is not None else None
    count = requested_quantity(text)
    if count is not None:
        return count, 0.95
    return None


def ambiguous_pick_number(text: str, options: list[dict] | None = None) -> int | None:
    """A plain number during a choice can be an index or a requested quantity; never choose on that alone."""
    if requested_quantity(text) is not None:
        return None
    parsed = parse_pick(text, options) if options else None
    t = rules.prepare(text)
    for name in sorted((n for o in options or [] for n in _names(o)), key=len, reverse=True):
        t = t.replace(name, " ")  # a number inside a piece's own name ("Two-tone ...") counts nothing
    t = re.sub(r"\btwo[- ]tone\b", " ", t)
    clean = re.sub(r"\b(?:first|second|third|1st|2nd|3rd)(?:\s+one)?\b|الاول|الثاني|الثالث", " ", t)
    clean = re.sub(r"\b(?:option|item|piece|number)\s*#?\s*\d+\b", " ", clean)
    clean = re.sub(r"\bsku[- ]?\d+\b", " ", clean)
    clean = re.sub(r"\b(?:9|14|18|21|22|24)\s*k?\s*(?:or|and|/|&)\s*(?:9|14|18|21|22|24)\s*(?:k|kt|karat)\b"
                   r"|\b(?:9|14|18|21|22|24)\s*(?:k|kt|karat)\s*(?:or|and|/|&)\s*(?:9|14|18|21|22|24)\b", " ", clean)
    clean = re.sub(r"\b\d+(?:\.\d+)?\s*(?:k|kt|karat|carat|ct|cm|mm|inch(?:es)?|aed|dirhams?|grams?|g)\b", " ", clean)
    clean = re.sub(r"\b(?:size|karat|carat|ct|cm|mm|inch|aed|dirhams?)\s*\d+(?:\.\d+)?\b", " ", clean)
    clean = re.sub(
        rf"\b{_CARDINAL_TOKEN}\s+(?:(?:small|tiny|little)\s+)?"
        r"(?:rub(?:y|ies|ys)|diamonds?|sapphires?|emeralds?|stones?)\b",
        " ",
        clean,
        flags=re.I,
    )
    clean = re.sub(r"\bone\s+(?=(?:with|that|which|who)\b)", " ", clean)
    matches = list(_CARDINAL.finditer(clean))
    if parsed and matches and all(match.group(1).lower() == "one" for match in matches):
        return None
    numbers = [_number_value(match.group(1)) for match in matches]
    return next((number for number in numbers if number is not None), None)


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
    m = re.search(r"\b(?:option|item|piece|number)\s*#?\s*([1-9])\b", t)
    if m and int(m.group(1)) <= len(options):
        return options[int(m.group(1)) - 1]["sku"]
    cleaned = t.strip(" .!,؟?،")
    for i, pat in enumerate(_ORDINALS):
        explicit_reference = re.search(rf"(?:\bthe\s+)?{pat}\s+{_ORDINAL_REFERENCE}\b", t)
        direct_choice = re.search(rf"\b(?:choose|pick|select|take|want|prefer|like)\s+(?:the\s+)?{pat}\b", t)
        if i < len(options) and (
                explicit_reference or direct_choice or re.fullmatch(rf"(?:the\s+)?{pat}", cleaned)):
            return options[i]["sku"]
    priced = [(float(o["total"]), o["sku"]) for o in options if o.get("total") not in (None, "")]
    if priced and re.search(r"\b(?:cheapest|cheaper one|lowest|least expensive|most affordable)\b", t):
        return min(priced)[1]
    if priced and re.search(r"\b(?:most expensive|priciest|highest price|dearest)\b", t):
        return max(priced)[1]
    # a description: 'the one with the emerald', 'the 22k one', 'the white gold one'; it must single out exactly one piece
    wanted = {"karat": {int(m) for m in re.findall(r"(\d{1,2})\s*k\b", t)},
              "colour": {c for c in ("yellow", "white", "rose") if re.search(rf"\b{c}\b", t)},
              "stone": {s for s in ("diamond", "ruby", "sapphire", "emerald", "pearl") if s in t}}
    worded_as_a_pick = re.search(
        r"\b(?:one|ones|piece|design|option|choose|pick|select|take|go with|go for)\b|"
        r"\b(?:the|that|this)\s+(?:\w+\s+){0,4}(?:ring|bangle|bracelet|necklace|chain|pendant|earrings?|band)\b", t)
    if any(wanted.values()) and worded_as_a_pick:
        def score(o):
            return ((o.get("karat") in wanted["karat"]) + (o.get("colour") in wanted["colour"])
                    + len(wanted["stone"] & set(o.get("stones") or [])))
        scores = sorted(((score(o), o["sku"]) for o in options), reverse=True)
        if scores and scores[0][0] > 0 and (len(scores) == 1 or scores[0][0] > scores[1][0]):
            return scores[0][1]
    return None


def is_stock_switch_request(text: str, options: list[dict]) -> str | None:
    prepared = rules.prepare(text)
    if not re.search(r"\b(?:instead|rather|switch|use|go with|take)\b", prepared):
        return None
    sku = parse_pick(text, options)
    return sku if sku and sku != "custom" else None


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
        state.stock_choice_first = False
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
        state.stock_choice_first = False
        state.bundle_sku, state.stock_step = answer, "bundle"
    else:
        state.stock_choice_first = False
        state.chosen_sku, state.stock_step = answer, "done"  # the exact piece is priced by the usual flow
    return True


def force_custom(state) -> None:
    """The customer asked for the custom quote: price the piece as a custom one even if a stock piece matched well."""
    state.chosen_sku, state.top_reliable, state.defer_to_stock = None, False, False
    state.stock_choice_first = False
    state.stock_option_queue = []
