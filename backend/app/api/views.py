"""Read models shared by the customer chat, the approval screen and the trace view."""
from __future__ import annotations

from datetime import datetime
from decimal import Decimal
from pathlib import Path

from app.approval.service import ack_required
from app.api.catalog import catalog_url
from app.api.fit import quote_fit
from app.messages.quick import quick_replies
from app.numcheck.format import format_number
from app.planner.guard import help_chips
from app.db.models import AuditLog, Case, Inbox, JobTicket, Outbox, PriceBook, QuoteBundle, QuoteRow
from app.pricing.types import Quote
from app.spec.schema import Spec
from app.tools.core import ToolContext
from app.tools.impl import MatchIn, match_inventory


def media_url(ctx: ToolContext, path: str | None) -> str | None:
    if not path:
        return None
    try:
        rel = Path(path).resolve().relative_to(ctx.media_dir.resolve())
    except ValueError:
        return None
    return "/api/media/" + rel.as_posix()


def _has_reference_photo(ctx: ToolContext, case: Case) -> bool:
    now = ctx.now()
    return any(
        photo.get("path") and photo.get("expires_at")
        and datetime.fromisoformat(photo["expires_at"]) > now
        and Path(photo["path"]).is_file()
        for photo in case.photos_json or []
    )


def piece_facts(ctx: ToolContext, sku: str, ar: bool) -> dict:
    """What a customer needs to tell stock pieces apart: karat, gold colour, weight and the stones set in it."""
    from app.pricing.repo import load_price_book
    from app.pricing.types import RowType
    rows = load_price_book(ctx.session)
    piece = next((r for r in rows if r.row_type is RowType.STOCK_PIECE and r.sku == sku), None)
    if piece is None:
        return {}
    rates = {r.id: r for r in rows if r.row_type is RowType.STONE_RATE}
    stones = []
    for s in piece.stones:
        rate = rates.get(s.stone_rate_id)
        label = (rate.stone_type if rate else "stone") or "stone"
        unit = "قيراط" if ar else "ct"
        if ar:
            from app.tools.impl import _STONE_NAMES
            label = _STONE_NAMES["ar"].get(label, "حجر")
        stones.append(f"{s.count} × {label}" + (f" {s.carat_each.normalize():f} {unit}" if s.carat_each is not None else ""))
    return {"karat": piece.karat, "colour": piece.colour, "weight_g": str(piece.weight_g) if piece.weight_g is not None else None,
            "stones": stones}


def conversation(ctx: ToolContext, case_id: str) -> list[dict]:
    msgs = [{"direction": "in", "kind": "message", "body": m.body, "ts": m.ts.isoformat(),
             "has_image": bool(m.image_path), "photo_url": f"/api/cases/{case_id}/photo/{m.id}" if m.image_path else None,
             "pdf_url": None, "quote": None} for m in
            ctx.session.query(Inbox).filter_by(case_id=case_id)]
    quotes = {q.id: q for q in ctx.session.query(QuoteRow).filter_by(case_id=case_id)}
    case = ctx.session.get(Case, case_id)
    st = (case.state_json if case else None) or {}
    ar = bool(case and case.language == "ar")
    offers = st.get("stock_options") or []
    offer_sets = st.get("stock_offer_sets") or []
    active_sku = st.get("chosen_sku")
    piece_name = {o["sku"]: (o.get("name_ar") if ar else o.get("name_en")) or o["sku"] for grp in [*offer_sets, offers] for o in grp}
    shown_sets = iter(offer_sets)
    bundle = ctx.session.query(QuoteBundle).filter_by(case_id=case_id).first()

    def card(m):
        q = quotes.get(m.quote_id) if m.quote_id and m.kind in ("quote", "reprice") else None
        if q is None:
            return None
        j = q.quote_json
        out = {"ref": q.id, "kind": j["kind"], "currency": j.get("currency", "AED"), "total_low": j["total_low"],
               "total_high": j["total_high"], "karat": j["karat"], "status": q.status, "version": q.version}
        preview = q.preview_json or {}
        out["preview"] = {"status": preview.get("status"), "label": preview.get("label"),
                          "image_url": media_url(ctx, preview.get("image_path"))}
        if bundle is not None and q.id in (bundle.custom_quote_id, bundle.stock_quote_id):  # one of the two options sent together
            out["option"] = "custom" if q.id == bundle.custom_quote_id else "stock"
            if bundle.stock_sku == "karats":  # the same piece in two karats: each card is labelled with its karat
                out["option_label"] = f"{j['karat']}K"
            elif out["option"] == "stock":
                out["piece"] = piece_name.get(bundle.stock_sku, bundle.stock_sku)
        return out

    def stock_options(m):
        """The pieces offered to the customer: real catalog photo, what the piece is (karat, colour, weight, stones) and the exact
        price the pricing engine gave (VAT included)."""
        if m.kind != "stock_options":
            return None
        mine = next(shown_sets, None) or offers  # the pieces THIS message offered (a changed search must not rewrite older messages)
        return [{"sku": o["sku"], "name": piece_name[o["sku"]], "price": o["total"], "currency": "AED",
                 "in_use": o["sku"] == active_sku,
                 "image_url": catalog_url(o.get("image_path")), **piece_facts(ctx, o["sku"], ar)} for o in mine]

    msgs += [{"direction": "out", "kind": m.kind, "body": m.body, "ts": m.sent_at.isoformat(), "has_image": False,
              "pdf_url": media_url(ctx, m.pdf_path), "quote": card(m), "options": stock_options(m)}
             for m in ctx.session.query(Outbox).filter_by(case_id=case_id)]
    return sorted(msgs, key=lambda m: m["ts"])


def _acceptable(ctx: ToolContext, case: Case, st: dict) -> list[str]:
    """Quotes with the customer that they can still accept (while a revision is prepared, the earlier one stays here)."""
    rows = ctx.session.query(QuoteRow).filter(QuoteRow.case_id == case.id, QuoteRow.status == "sent").order_by(QuoteRow.id)
    current = {st.get("quote_id"), st.get("revises_quote_id"), *(st.get("bundle_approved") or [])}
    return [row.id for row in rows if row.id in current]


def case_view(ctx: ToolContext, case: Case) -> dict:
    st = case.state_json or {}
    pending_fields = st.get("pending_fields", [])
    has_reference_photo = _has_reference_photo(ctx, case)
    if (st.get("stock_step") == "pick_answer" and "stock_more_confirmation" not in pending_fields
            and not st.get("pick_to_confirm") and not st.get("escalation")):
        pending_fields = ["stock_pick"]
    chips = quick_replies(pending_fields, st.get("suggestion"), case.language, st.get("confirming", []),
                          ((st.get("spec") or {}).get("size_candidates") or []), st.get("stock_options") or [],
                          ((st.get("spec") or {}).get("karat_candidates") or []), ((st.get("spec") or {}).get("carat_candidates") or []),
                          has_budget=bool((((st.get("spec") or {}).get("budget_aed")) or {}).get("value") is not None),
                          pick_disambiguation_number=st.get("pick_disambiguation_number"),
                          pick_to_confirm=st.get("pick_to_confirm"),
                          budget_candidates=st.get("budget_range_candidates") or [],
                          has_more_options=bool(st.get("stock_option_queue")),
                          has_reference_photo=has_reference_photo)
    if "tweak_carat" in pending_fields:
        chips = [{"field": "tweak_carat", "label": f"{c} ct" if case.language != "ar" else f"{format_number(Decimal(c), 'ar')} قيراط",
                  "value": f"{c} carat" if case.language != "ar" else f"{c} قيراط"} for c in st.get("tweak_options") or []]
    if st.get("help_chips") and not st.get("finished"):  # after an out-of-scope or unreadable message: the way back, as taps
        offer_stock = bool(ctx.settings.stock_choice_enabled and st.get("stock_step") is None and not st.get("quote_id"))
        chips = chips[:12] + help_chips(case.language, stock=offer_stock)
    return {"case_id": case.id, "status": case.status, "language": case.language, "waiting": st.get("waiting"),
            "pending_fields": pending_fields, "finished": st.get("finished", False),
            "acceptable_quotes": (acceptable := _acceptable(ctx, case, st)),
            "can_reply": not st.get("finished", False) or bool(acceptable),
            "outcome": st.get("outcome"), "quote_status": st.get("quote_status"),
            "piece_type": ((st.get("spec") or {}).get("piece_type") or {}).get("value"),
            "needs_person": (str(st.get("escalation") or "").startswith("customer_")
                            or bool(st.get("price_failure") and st.get("quote_status") in (None, "draft"))),  # waiting for the jeweller to call, not for a quote
            "quick_replies": chips, "messages": conversation(ctx, case.id)}


def stone_rows(spec: Spec, flag_below: float) -> list[dict]:
    """One row per stone entry, so the photo's side stones and the customer's centre stone are never blended into one line."""
    rows = []
    for s in spec.stones.value or []:
        fields = ["type"] + (["carat"] if s.carat_each is not None else []) + (["count"] if s.role == "side" else [])
        provs = [s.p(f) for f in fields]
        low = min(provs, key=lambda p: p.confidence)
        what = "unknown stones" if s.type in ("", "unknown") else s.type
        text = f"{s.count} x {what}" if s.role == "side" else what
        if s.carat_each is not None:
            text += f", {s.carat_each} ct" + (" each" if s.role == "side" else "")
        elif s.role == "center" and spec.carat_deferred:
            text += ", size to be matched to the photo"
        sources = sorted({p.source for p in provs if p.source})
        rows.append({"field": "centre_stone" if s.role == "center" else "side_stones", "value": text,
                     "confidence": low.confidence, "source": ", ".join(sources) or None,
                     "flagged": low.confidence < flag_below or not s.claimed and s.role == "side"})
    return rows


SPEC_LABELS = {"piece_type": "Piece", "metal": "Metal", "karat": "Karat", "colour": "Gold colour", "size": "Size", "engraving": "Engraving",
               "budget_aed": "Budget (AED)", "centre_stone_change": "Centre stone change", "stone_count_change": "Stone count change"}


def spec_rows(spec: Spec, flag_below: float) -> list[dict]:
    """Flat rows for the approval screen: value, confidence, source, and whether it needs a closer look."""
    def show(name, a):
        v = a.value
        if v is None:
            return None
        if name == "stones":
            return ", ".join(f"{s.count}x {s.type}" + (f" {s.carat_each}ct" if s.carat_each else "") +
                             f" ({s.role})" for s in v)
        if name == "karat":
            return f"{v}K"
        if name == "size":
            n = f"{v.number:f}".rstrip("0").rstrip(".") if hasattr(v.number, "normalize") else str(v.number)
            return (f"US {n}" if v.kind == "ring_size_ae" else f"{n} in" if v.kind == "bangle_in" else
                    f"{n} cm" if v.kind == "length_cm" else f"{n} mm")
        if name == "stone_count_change":
            shown = spec.photo.visible_stones if spec.photo and spec.photo.available else None
            return f"{v} side stones requested" + (f" (the photo shows {shown})" if shown else "")
        if name == "budget_aed" and spec.budget_scope == "per_piece":
            return f"{v} per piece"
        return str(v)
    rows = []
    # (the customer's own words are in the conversation; "centre stone change", "stone count change" and an engraving nobody mentioned
    # are not shown as empty rows)
    for name in ("piece_type", "metal", "karat", "colour", "stones", "centre_stone_change", "stone_count_change", "size", "engraving", "budget_aed"):
        if name == "stones":
            rows += stone_rows(spec, flag_below)
            continue
        a = getattr(spec, name)
        if a.value is None and name in ("centre_stone_change", "stone_count_change", "engraving", "metal"):
            continue
        if name == "size" and a.value is None and (spec.size_deferred or spec.piece_type.value not in ("ring", "bangle")):
            if spec.size_deferred:
                rows.append({"field": "size", "label": "Size", "value": "to be decided later (the jeweller confirms it)", "confidence": 1.0,
                             "source": "customer", "flagged": True})
            continue
        if name == "budget_aed" and spec.style_notes.present and spec.style_notes.source and spec.style_notes.source.value == "customer_modification":
            rows.append({"field": "customer_note", "label": "Extra request (for you)", "value": spec.style_notes.value, "confidence": 1.0,
                         "source": "customer", "flagged": True})
        if name == "budget_aed" and spec.based_on_sku:  # (the 'based on' row sits just before the budget)
            rows.append({"field": "based_on", "label": "Based on stock piece", "value": f"{spec.based_on_sku} · {spec.based_on_name}",
                         "confidence": 1.0, "source": "customer", "flagged": False})
        rows.append({"field": name, "label": SPEC_LABELS.get(name, name.replace("_", " ")), "value": show(name, a), "confidence": a.confidence,
                     "source": a.source.value if a.source else None,
                     "flagged": (a.value is None and name in ("piece_type", "karat", "colour", "size"))
                     or (a.value is not None and a.confidence < flag_below)})
    for r in rows:  # every row has a readable label ("Centre stone", "Side stones")
        r.setdefault("label", str(r["field"]).replace("_", " ").capitalize())
    return rows


def option_facts(ctx: ToolContext, q: QuoteRow) -> list[str]:
    """What an option of a bundle is, in short phrases: karat and colour, weight, stones, size."""
    j = q.quote_json
    spec = Spec.model_validate(q.spec_json) if q.spec_json else Spec()
    out = []
    colour = spec.colour.value if spec.colour.present else None
    piece = spec.piece_type.value if spec.piece_type.present else None
    out.append(" ".join(x for x in (f"{j['karat']}K", f"{colour} gold" if colour else "gold", piece) if x))
    lo, hi = j.get("weight_low_g"), j.get("weight_high_g")
    if lo:
        out.append(f"{lo} g" if lo == hi else f"about {lo} to {hi} g (estimate)")
    c = spec.centre_stone()
    if c is not None and c.type not in ("", "unknown"):
        out.append(f"{c.type}" + (f" {c.carat_each:f}".rstrip("0").rstrip(".") + " ct" if c.carat_each is not None else ""))
    if spec.size.present and piece in ("ring", "bangle"):
        n = f"{spec.size.value.number:f}".rstrip("0").rstrip(".")
        out.append(f"size {n}")
    return out


def bundle_view(ctx: ToolContext, row: QuoteRow) -> dict | None:
    """The custom + stock pair this quote belongs to, as the approval screen shows it: both options side by side."""
    from app.approval.bundle import bundle_of, option_of, quote_ids
    b = bundle_of(ctx.session, row.id)
    if b is None:
        return None
    karats = b.stock_sku == "karats"
    piece = None if karats else ctx.session.query(PriceBook).filter(PriceBook.sku == b.stock_sku).first()
    options = []
    for opt, qid in quote_ids(b).items():
        q = ctx.session.get(QuoteRow, qid)
        flags = list(q.flags_json or [])
        item = {"option": opt, "quote_id": qid, "status": q.status, "kind": q.kind, "version": q.version,
                "facts": option_facts(ctx, q),
                "total_low": q.quote_json["total_low"], "total_high": q.quote_json["total_high"], "flags": flags,
                "ack_required": ack_required(flags)}
        if karats:
            item["label"] = f"{q.quote_json['karat']}K"
        if opt == "stock" and not karats:
            item.update({"sku": b.stock_sku, "name_en": piece.name_en if piece else None, "name_ar": piece.name_ar if piece else None,
                         "image_url": catalog_url(piece.image_path if piece else None)})
        options.append(item)
    return {"id": b.id, "kind": "karats" if karats else "custom_stock", "status": b.status, "this": option_of(b, row.id), "decided_by": b.decided_by,
            "decided_at": b.decided_at.isoformat() if b.decided_at else None, "options": options}


def quote_detail(ctx: ToolContext, row: QuoteRow) -> dict:
    spec = Spec.model_validate(row.spec_json) if row.spec_json else Spec()
    quote = Quote.model_validate(row.quote_json)
    matches = match_inventory(ctx, MatchIn(spec=spec))
    case = ctx.session.get(Case, row.case_id)
    st = (case.state_json if case else None) or {}
    awaiting_followup = (
        st.get("approval_followup_pending")
        and st.get("approval_followup_quote_id") == row.id
    )
    followup_threads = [
        {key: thread.get(key) for key in ("instruction", "started_at", "completed_at", "outcome", "messages")}
        for thread in st.get("approval_followup_history", [])
        if thread.get("quote_id") == row.id
    ]
    prev = row.preview_json or {}
    versions = [{"id": q.id, "version": q.version, "status": q.status, "kind": q.kind,
                 "total_low": q.quote_json["total_low"], "total_high": q.quote_json["total_high"]}
                for q in ctx.session.query(QuoteRow).filter_by(case_id=row.case_id).order_by(QuoteRow.version)]
    ticket = ctx.session.query(JobTicket).filter_by(quote_id=row.id).first()
    flags = list(row.flags_json or [])
    return {
        "quote_id": row.id, "case_id": row.case_id, "version": row.version, "status": row.status,
        "supersedes": row.supersedes, "kind": row.kind, "language": case.language if case else "en",
        "flags": flags, "ack_required": [f for f in ack_required(flags) ],
        "needs_close_look": any(f.startswith(("low_confidence", "missing", "side_stones", "preview", "over_budget", "may_exceed", "implausible", "unsupported", "photo:stones", "unconfirmed",
                                          "photo:colour_conflict", "photo:two_tone", "customer_change")) for f in flags),
        "spec": spec.model_dump(mode="json"),
        "spec_rows": spec_rows(spec, ctx.settings.flag_below_confidence),
        "photo": ({**spec.photo.model_dump(mode="json"), "conflict": spec.photo_conflict()} if spec.photo else None),
        "quote": quote.model_dump(mode="json"),
        "matches": [{**m.model_dump(mode="json"), "image_url": catalog_url(m.image_path)} for m in matches.candidates],
        "chosen_sku": st.get("chosen_sku") or (st.get("top_sku") if st.get("top_reliable") else None),
        "confirmed_weight_g": st.get("confirmed_weight_g"), "making_override_aed": st.get("making_override_aed"),
        "preview": {"status": prev.get("status"), "label": prev.get("label"),
                    "image_url": media_url(ctx, prev.get("image_path")),
                    "glb_url": "/api/assets/demo_ring.glb" if prev.get("glb_path") else None,
                    "glb_note": prev.get("glb_note"), "error": prev.get("error"), "provider": prev.get("provider")},
        "versions": versions, "approved_by": row.approved_by, "rejected_reason": row.rejected_reason,
        "job_ticket_id": ticket.id if ticket else None, "conversation": conversation(ctx, row.case_id),
        "awaiting_customer_followup": bool(awaiting_followup),
        "followup_instruction": st.get("approval_followup_instruction") if awaiting_followup else None,
        "followup_threads": followup_threads,
        "bundle": bundle_view(ctx, row),
        "fit": quote_fit(ctx, row),
    }


def summarize_step(tool: str, out: dict | None, error: str | None) -> str:
    """One readable line per step for the trace view (jeweller-only; shows the numbers the code produced)."""
    if error:
        return f"failed: {error}"
    out = out or {}
    try:
        if tool == "extract_spec":
            flags = out.get("spec", {}).get("flags", [])
            return f"method {out.get('method')}; flags: {', '.join(flags) or 'none'}"
        if tool == "ask_customer":
            qs = [q["field"] for q in out.get("questions", [])]
            return f"asked about: {', '.join(qs)}" if qs else "nothing left to ask"
        if tool == "get_gold_rate":
            rates = out.get("rates", [])
            stale = [f"{r['karat']}K" for r in rates if r.get("stale")]
            return f"{len(rates)} karat rates read" + (f"; stale: {', '.join(stale)}" if stale else "")
        if tool == "match_inventory":
            c = (out.get("candidates") or [None])[0]
            if not c:
                return "no stock pieces"
            reliable = out["match"]["reliable_match_found"]
            return f"best {c['sku']} at {round(c['match_score'] * 100)}%" + ("" if reliable else " (not reliable)")
        if tool == "price_quote":
            q = out.get("quote")
            if out.get("status") != "ok" or not q:
                return f"{out.get('status')}: {out.get('error')}"
            tot = q["total_low"] if q["total_low"] == q["total_high"] else f"{q['total_low']} to {q['total_high']}"
            return f"{out['quote_id']} {q['kind']} AED {tot}"
        if tool == "render_preview":
            p = out.get("preview", {})
            return f"preview {p.get('status')} via {p.get('provider')} in {p.get('elapsed_ms')} ms"
        if tool == "request_approval":
            return f"{out.get('quote_id')} awaiting approval; flags: {', '.join(out.get('flags', [])) or 'none'}"
        if tool == "send_quote":
            return f"{out.get('status')}" + (f": {out['detail']}" if out.get("detail") else "")
        if tool == "create_job_ticket":
            return f"ticket {out.get('ticket_id')}"
        if tool == "watch_rate":
            return f"baseline {out.get('baseline_rate')}, threshold {out.get('threshold_pct')}%"
        if tool in ("wait_customer", "wait_jeweller"):
            esc = f" ({out['escalation']})" if out.get("escalation") else ""
            return f"waiting for the {out.get('waiting_for')}{esc}"
        if tool == "finish":
            return f"case {out.get('outcome')}"
    except (KeyError, TypeError, IndexError):
        pass
    return ""


def trace(ctx: ToolContext, case_id: str) -> list[dict]:
    rows = ctx.session.query(AuditLog).filter_by(case_id=case_id).order_by(AuditLog.step_no).all()
    return [{"step": r.step_no, "ts": r.ts.isoformat(), "tool": r.tool, "decided_by": r.decided_by,
             "reason": r.reason, "input": r.input_json, "output": r.output_json, "confidence": r.confidence,
             "latency_ms": r.latency_ms, "error": r.error, "summary": summarize_step(r.tool, r.output_json, r.error)}
            for r in rows]


_FIELD_WORDS = {"piece_type": "the type of piece", "karat": "the gold karat", "size": "the size", "colour": "the gold colour",
                "stone_type": "the stone type", "stone_carat": "the centre stone size", "side_stone_type": "the side stones' type",
                "side_stone_carat": "the side stones' size", "budget_aed": "the budget"}


def attention_reason(escalation: str | None, price_failure: str | None) -> tuple[str, str]:
    """(what happened, what to do) in plain words, instead of a raw code like customer_did_not_answer:colour."""
    if price_failure:
        if price_failure.startswith("needs_input:"):
            return ("This request cannot be priced yet. " + price_failure.split(":", 1)[1].strip(),
                    "Ask the customer for the missing detail, or set it yourself in the quote editor.")
        return (price_failure, "Fix the cause (for example enter today's gold rate on the Gold rate page); the case resumes.")
    esc = escalation or ""
    if esc.startswith("customer_did_not_answer"):
        fields = [_FIELD_WORDS.get(f, f) for f in esc.partition(":")[2].split(",") if f]
        return (f"The customer was asked about {', '.join(fields) or 'a required detail'} and did not give a usable answer.",
                "Contact the customer, or fill the detail in yourself.")
    if esc.startswith("customer_asked_for_jeweller"):
        return ("The customer asked to talk to the jeweller.", "Contact the customer.")
    if esc == "customer_multi_piece_request":
        return ("The customer wants more than one piece (see the design notes).",
                "Prepare a quote for each piece and confirm the total with them.")
    if esc == "customer_quantity_request":
        return ("The customer requested multiple units of a piece.", "Confirm availability and the total for the requested quantity.")
    if esc == "customer_customization_requires_jeweller":
        return ("The customer selected a stock piece and requested a custom design.",
                "Review the requested changes and prepare an estimate. Do not approve the stock piece as-is.")
    if esc == "customer_multiple_stones_require_jeweller":
        return ("The customer is considering multiple stone types in one piece.",
                "Confirm the stone placement and sizes before preparing any quote.")
    if esc == "customer_prefers_stock_piece":
        return ("The customer would rather have one of the stock pieces shown.",
                "Contact them about that piece; do not send the open quote as it is.")
    if esc == "customer_wants_change_after_quote":
        return ("The customer asked for a change to a quote they were sent.",
                "Read the chat, then edit or prepare a quote for the change; the sent quote is still open to them.")
    if esc == "customer_unclear_stock_choice":
        return ("The customer could not clarify the stock choice or quantity.", "Contact the customer to confirm what they want.")
    if esc == "number_check_blocked":
        return ("A message did not pass the automatic number check, so nothing was sent to the customer.",
                "Open the trace to see which number differed.")
    if esc.startswith("tool_error"):
        return (f"A step failed ({esc.partition(':')[2] or 'unknown'}).", "Open the trace to see the error.")
    if esc in ("no_legal_move", "step_limit"):
        return ("The assistant could not decide the next step.", "Open the trace, then continue the case by hand.")
    return (esc or "This case needs a person to look at it.", "Open the trace for the details.")


def attention_view(ctx, case: Case) -> dict:
    """What the jeweller sees for a case that needs attention: the reason in words, the request, and what is known so far."""
    st = case.state_json or {}
    what, todo = attention_reason(st.get("escalation"), st.get("price_failure"))
    first = ctx.session.query(Inbox).filter_by(case_id=case.id).order_by(Inbox.id).first()
    rows, flags = [], []
    if case.spec_json:
        try:
            spec = Spec.model_validate(case.spec_json)
            rows = [r for r in spec_rows(spec, ctx.settings.flag_below_confidence) if r["value"] is not None]
            flags = spec.flags
        except Exception:  # an old or partial snapshot must not hide the case itself
            rows = []
    by = {r["field"]: str(r["value"]) for r in rows}
    summary = " ".join(x for x in (by.get("karat"), by.get("colour") if by.get("karat") else None, by.get("piece_type")) if x) or "Custom request"
    if by.get("centre_stone"):
        summary += f" with {by['centre_stone'].split(',')[0]}"
    return {"case_id": case.id, "status": "Needs attention", "reason": what, "next_step": todo,
            "summary": summary, "since": (case.updated_at or case.created_at).isoformat(), "started": case.created_at.isoformat(),
            "has_photo": _has_reference_photo(ctx, case), "waiting_for": st.get("waiting"),
            "escalation": st.get("escalation"), "price_failure": st.get("price_failure"), "language": case.language,
            "request": first.body if first else "", "spec_rows": rows, "flags": flags}
