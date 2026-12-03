import time
from decimal import Decimal as D

import pytest

from app.approval.service import ApprovalError, approve, reject
from app.db.models import JobTicket, NumberCheckLog, Outbox, QuoteRow, RateWatch, Reminder
from app.messages import templates as T
from app.numcheck.check import check_quote_text, check_text
from app.preview.render import PreviewProvider, PreviewProviderError, render_preview as run_preview
from app.pricing.types import Quote
from app.spec.schema import KARATS, Spec
from app.tools import REGISTRY, call_tool
from tests.conftest import rate


def spec_from(ctx, text, **kw):
    return call_tool("extract_spec", ctx, {"text": text, **kw}).spec


# ------------------------------------------------------------------ registry
def test_all_ten_core_tools_and_the_stock_choice_tools_are_registered():
    core = {"extract_spec", "ask_customer", "match_inventory", "get_gold_rate", "price_quote",
            "render_preview", "request_approval", "send_quote", "create_job_ticket", "watch_rate"}
    stock = {"offer_stock_choice", "show_stock_options", "price_bundle", "price_karats", "confirm_details", "request_bundle_approval", "send_bundle"}
    assert set(REGISTRY) == core | stock


def test_call_tool_validates_input(ctx):
    with pytest.raises(Exception):
        call_tool("price_quote", ctx, {"case_id": "c1"})  # spec missing


# ------------------------------------------------------------------ extract + ask
def test_demo_scenario_asks_exactly_one_question_ring_size(ctx):
    spec = spec_from(ctx, "Like this, in 18K rose gold ring, under AED 6,000")
    out = call_tool("ask_customer", ctx, {"spec": spec.model_dump(mode="json"), "case_id": "c1"})
    assert [q.field for q in out.questions] == ["size"] and not out.done
    assert ctx.session.query(Outbox).filter_by(kind="question").count() == 1


def test_budget_is_asked_once_and_only_after_the_required_questions(ctx):
    spec = spec_from(ctx, "gold ring")  # karat missing
    out = call_tool("ask_customer", ctx, {"spec": spec})
    assert [q.field for q in out.questions] == ["karat"]  # one required question, never the budget next to it
    done = spec_from(ctx, "18K rose gold ring size 12")
    assert call_tool("ask_customer", ctx, {"spec": done}).done  # a complete first message is not held up for a budget
    out = call_tool("ask_customer", ctx, {"spec": done, "budget_ok": True})
    assert [q.field for q in out.questions] == ["budget_aed"]  # nothing required left: the budget, on its own
    assert call_tool("ask_customer", ctx, {"spec": done, "budget_ok": True, "already_asked": ["budget_aed"]}).done


def test_ask_customer_arabic_and_karat_options_pass_number_check(ctx):
    spec = spec_from(ctx, "خاتم ذهب")
    out = call_tool("ask_customer", ctx, {"spec": spec, "language": "ar"})
    assert [q.field for q in out.questions] == ["karat"] and "عيار" in out.questions[0].text
    en = call_tool("ask_customer", ctx, {"spec": spec_from(ctx, "gold ring"), "language": "en"})
    karat_q = en.questions[0]
    assert karat_q.field == "karat"
    assert "24K" in karat_q.text and check_text(karat_q.text, KARATS).ok


def test_extract_then_answer_flow(ctx):
    spec = spec_from(ctx, "18K rose gold ring")
    spec2 = call_tool("extract_spec", ctx, {"text": "14", "existing_spec": spec, "answering_field": "size"}).spec
    assert spec2.size.value.number == D("14")
    assert call_tool("ask_customer", ctx, {"spec": spec2, "already_asked": ["budget_aed"]}).done  # budget asked once already


# ------------------------------------------------------------------ gold rate
def test_get_gold_rate_latest_and_staleness(ctx, db, now):
    from datetime import datetime
    from app.pricing.repo import append_gold_rate
    append_gold_rate(db, 18, D("231.00"), effective_at=datetime(2026, 11, 15, 11, 0))
    out = call_tool("get_gold_rate", ctx, {"karat": 18})
    assert [r.rate_aed_per_g for r in out.rates] == [D("231.00")] and not out.rates[0].stale
    assert len(call_tool("get_gold_rate", ctx, {}).rates) == 6
    ctx.now = lambda: datetime(2026, 11, 20, 12, 0)
    assert all(r.stale for r in call_tool("get_gold_rate", ctx, {}).rates)


# ------------------------------------------------------------------ match
def test_match_returns_three_closest_with_exact_prices(ctx):
    spec = spec_from(ctx, "18K rose gold solitaire ring with a 0.5 carat diamond")
    out = call_tool("match_inventory", ctx, {"spec": spec})
    assert len(out.candidates) == 3
    top = out.candidates[0]
    assert top.sku == "SKU-001" and top.reliable and top.total == D("6130.69")
    assert all(c.quote is not None for c in out.candidates)
    assert [c.match_score for c in out.candidates] == sorted((c.match_score for c in out.candidates), reverse=True)
    assert out.match.candidates[0].explanations  # per-attribute explanations for the trace


def test_match_nothing_reliable_for_unlike_request(ctx):
    spec = spec_from(ctx, "22K yellow gold bracelet")
    out = call_tool("match_inventory", ctx, {"spec": spec})
    assert not out.match.reliable_match_found


# ------------------------------------------------------------------ price_quote
def test_price_quote_stock_exact_persists_draft(ctx):
    spec = spec_from(ctx, "18K rose gold ring")
    out = call_tool("price_quote", ctx, {"case_id": "c1", "spec": spec, "sku": "SKU-001"})
    assert out.status == "ok" and out.quote.total_low == D("6130.69") and out.quote_id.startswith("Q-2026-")
    row = ctx.session.get(QuoteRow, out.quote_id)
    assert row.status == "draft" and row.kind == "exact"


def test_price_quote_custom_range_and_supersedes_older_draft(ctx):
    spec = spec_from(ctx, "18K rose gold ring")
    a = call_tool("price_quote", ctx, {"case_id": "c1", "spec": spec})
    b = call_tool("price_quote", ctx, {"case_id": "c1", "spec": spec})
    assert a.quote.kind.value == "range" and (a.quote.total_low, a.quote.total_high) == (D("1102.50"), D("1606.50"))
    assert ctx.session.get(QuoteRow, a.quote_id).status == "superseded" and b.version == 2


def test_price_quote_needs_stone_carat(ctx):
    spec = spec_from(ctx, "18K white gold ring with a diamond")
    out = call_tool("price_quote", ctx, {"case_id": "c1", "spec": spec})
    assert out.status == "needs_input" and out.missing == "stone_carat"


def test_price_quote_leaves_out_unpriceable_side_stones_and_flags_them(ctx):
    spec = spec_from(ctx, "18K white gold ring with a 0.3 carat diamond and 8 side diamonds")
    out = call_tool("price_quote", ctx, {"case_id": "c1", "spec": spec})
    assert out.status == "ok" and any("Side stones" in a for a in out.quote.assumptions)
    assert "side_stones_unpriced" in ctx.session.get(QuoteRow, out.quote_id).flags_json


def test_price_quote_refuses_without_rate(ctx):
    from datetime import datetime
    ctx.now = lambda: datetime(2026, 12, 30, 12, 0)  # rate log is older than max_rate_age_hours
    spec = spec_from(ctx, "18K rose gold ring")
    out = call_tool("price_quote", ctx, {"case_id": "c1", "spec": spec})
    assert out.status == "refused" and "older" in out.error


# ------------------------------------------------------------------ preview
class Slow(PreviewProvider):
    name = "slow"

    def generate(self, prompt, reference, spec):
        time.sleep(2)
        return b"x", "image/png"


class Broken(PreviewProvider):
    name = "broken"

    def generate(self, prompt, reference, spec):
        raise PreviewProviderError("GPU on fire")


def test_preview_offline_demo_is_labelled(ctx):
    spec = spec_from(ctx, "18K rose gold ring with a diamond")
    out = call_tool("render_preview", ctx, {"case_id": "c1", "spec": spec})
    assert out.preview.status == "ok" and "Illustration only" in out.preview.label
    assert out.preview.image_path.endswith(".png") and out.preview.mime == "image/png" and out.preview.glb_note
    from PIL import Image
    with Image.open(out.preview.image_path) as image:
        assert image.size == (1200, 480)


def test_preview_prompt_preserves_custom_stone_details(ctx):
    from app.preview.render import build_prompt
    spec = spec_from(ctx, "18K rose gold ring with a 0.5 carat diamond and 6 side rubies")
    prompt = build_prompt(spec).lower()
    assert "three-panel triptych" in prompt and "front view" in prompt and "side view" in prompt and "top view" in prompt
    assert "diamond" in prompt and "ruby" in prompt and "side stones" in prompt


def test_comfyui_can_render_a_concept_without_a_customer_photo(ctx):
    from app.preview.render import ComfyUIProvider
    provider = ComfyUIProvider(ctx.settings)
    prompt = "three-view design"
    text_to_image = provider._workflow(None, prompt)
    assert text_to_image["empty_latent"]["class_type"] == "EmptyLatentImage"
    assert "reference_image" not in text_to_image
    image_to_image = provider._workflow("ring.png", prompt)
    assert image_to_image["reference_image"]["inputs"]["image"] == "ring.png"
    assert "empty_latent" not in image_to_image


def test_preview_timeout_never_blocks(ctx):
    spec = spec_from(ctx, "18K rose gold ring")
    t0 = time.perf_counter()
    res = run_preview(spec, settings=ctx.settings, media_dir=ctx.media_dir, case_id="c1", provider=Slow(), timeout=0.2)
    assert res.status == "timeout" and time.perf_counter() - t0 < 1.0


def test_preview_failure_is_a_status_not_an_exception(ctx):
    spec = spec_from(ctx, "18K rose gold ring")
    res = run_preview(spec, settings=ctx.settings, media_dir=ctx.media_dir, case_id="c1", provider=Broken())
    assert res.status == "failed" and "GPU on fire" in res.error


def test_preview_disabled_is_skipped(ctx):
    ctx.settings = ctx.settings.model_copy(update={"preview_provider": "none"})
    out = call_tool("render_preview", ctx, {"case_id": "c1", "spec": Spec()})
    assert out.preview.status == "skipped"


# ------------------------------------------------------------------ approval -> send -> ticket -> watch
def make_quote(ctx, text="18K rose gold ring", **extra):
    spec = spec_from(ctx, text)
    out = call_tool("price_quote", ctx, {"case_id": "c1", "spec": spec, **extra})
    return out.quote_id, out.quote


def test_nothing_sends_without_approval(ctx):
    qid, _ = make_quote(ctx)
    assert call_tool("send_quote", ctx, {"quote_id": qid}).status == "not_approved"  # draft
    call_tool("request_approval", ctx, {"quote_id": qid})
    assert call_tool("send_quote", ctx, {"quote_id": qid}).status == "not_approved"  # pending
    reject(ctx.session, qid, "jeweller", "weight too low", ctx.now())
    assert call_tool("send_quote", ctx, {"quote_id": qid}).status == "not_approved"  # rejected
    assert ctx.session.query(Outbox).filter_by(kind="quote").count() == 0


def test_approved_quote_is_sent_once_with_checked_numbers(ctx):
    qid, quote = make_quote(ctx, sku="SKU-001")
    app = call_tool("request_approval", ctx, {"quote_id": qid})
    assert app.status == "pending_approval"
    approve(ctx.session, qid, "jeweller", ctx.now())
    out = call_tool("send_quote", ctx, {"quote_id": qid})
    assert out.status == "sent" and "6,130.69" in out.message and check_quote_text(out.message, quote).ok
    assert ctx.session.get(QuoteRow, qid).status == "sent"
    assert call_tool("send_quote", ctx, {"quote_id": qid}).status == "not_approved"  # no double send
    assert ctx.session.query(NumberCheckLog).filter_by(ok=True).count() == 1


def test_arabic_quote_message(ctx):
    qid, quote = make_quote(ctx)  # range quote
    call_tool("request_approval", ctx, {"quote_id": qid})
    approve(ctx.session, qid, "j", ctx.now())
    out = call_tool("send_quote", ctx, {"quote_id": qid, "language": "ar"})
    assert out.status == "sent" and "درهم" in out.message and "١٬١٠٢٫٥٠" in out.message
    assert check_quote_text(out.message, quote).ok


def test_number_mismatch_blocks_send_and_is_logged(ctx, monkeypatch):
    qid, _ = make_quote(ctx, sku="SKU-001")
    call_tool("request_approval", ctx, {"quote_id": qid})
    approve(ctx.session, qid, "j", ctx.now())
    from app.llm.talk import Composed
    import app.messages.speak as speak_mod
    monkeypatch.setattr(speak_mod, "speak", lambda *a, **k: Composed("Your total is AED 5,999.00", "llm"))
    out = call_tool("send_quote", ctx, {"quote_id": qid})
    assert out.status == "blocked"
    assert ctx.session.get(QuoteRow, qid).status == "approved"  # still unsent
    assert ctx.session.query(Outbox).filter_by(kind="quote").count() == 0
    bad = ctx.session.query(NumberCheckLog).filter_by(ok=False).one()
    assert "5999.00" in bad.mismatches_json


def test_pdf_with_wrong_number_blocks_send(ctx):
    qid, _ = make_quote(ctx, sku="SKU-001")
    call_tool("request_approval", ctx, {"quote_id": qid})
    approve(ctx.session, qid, "j", ctx.now())
    ctx.pdf_renderer = lambda c, row, q, lang: ("x.pdf", "Total AED 6,130.96")
    out = call_tool("send_quote", ctx, {"quote_id": qid})
    assert out.status == "blocked" and ctx.session.query(Outbox).count() == 0
    assert ctx.session.query(NumberCheckLog).filter_by(target="pdf", ok=False).count() == 1


def test_request_approval_flags_low_confidence_and_failed_preview(ctx):
    spec = spec_from(ctx, "gold ring in 18K")  # no colour, no size
    out = call_tool("price_quote", ctx, {"case_id": "c1", "spec": spec})
    row = ctx.session.get(QuoteRow, out.quote_id)
    row.preview_json = {"status": "timeout"}
    app = call_tool("request_approval", ctx, {"quote_id": out.quote_id})
    assert app.needs_close_look and "preview:timeout" in app.flags and "missing:size" in app.flags


def test_approve_requires_pending(ctx):
    qid, _ = make_quote(ctx)
    with pytest.raises(ApprovalError):
        approve(ctx.session, qid, "j", ctx.now())


def test_job_ticket_needs_approval_and_is_idempotent(ctx):
    qid, _ = make_quote(ctx, sku="SKU-001")
    with pytest.raises(ApprovalError):
        call_tool("create_job_ticket", ctx, {"quote_id": qid})
    call_tool("request_approval", ctx, {"quote_id": qid})
    approve(ctx.session, qid, "j", ctx.now())
    t1 = call_tool("create_job_ticket", ctx, {"quote_id": qid})
    t2 = call_tool("create_job_ticket", ctx, {"quote_id": qid})
    assert t1.ticket_id == t2.ticket_id and t1.ticket_id.startswith("JT-2026-")
    ticket = ctx.session.get(JobTicket, t1.ticket_id)
    assert ticket.spec_json["karat"]["value"] == 18 and ticket.target_weight_g == D("5.250")


def test_watch_rate_creates_watch_and_reminder_once(ctx):
    qid, quote = make_quote(ctx, sku="SKU-001")
    w = call_tool("watch_rate", ctx, {"quote_id": qid, "follow_up_days": 3})
    assert w.baseline_rate == D("225.00") and w.threshold_pct == D("1.0") and w.reminder_id
    again = call_tool("watch_rate", ctx, {"quote_id": qid})
    assert again.watch_id == w.watch_id
    assert ctx.session.query(RateWatch).count() == 1
    rem = ctx.session.query(Reminder).one()
    assert (rem.due_at - ctx.now()).days == 3


# ------------------------------------------------------------------ templates
@pytest.mark.parametrize("lang", ["en", "ar"])
def test_templates_contain_no_literal_digits(lang):
    for name, text in T.TEMPLATES[lang].items():
        assert not T.template_has_digits(text), f"{lang}/{name} contains a digit"


def test_template_names_match_between_languages():
    assert T.TEMPLATES["en"].keys() == T.TEMPLATES["ar"].keys()


def test_render_rejects_floats():
    with pytest.raises(TypeError):
        T.render("quote_exact", "en", total=6130.69)


@pytest.mark.parametrize("lang", ["en", "ar"])
def test_reprice_messages_pass_number_check(book, rates, now, lang):
    from app.numcheck.check import check_text, allowed_from_quote
    from app.pricing.engine import price
    from app.pricing.types import PriceRequest
    old = price(PriceRequest(karat=18, piece_type="ring"), book, rates, now)
    new_rates = [r for r in rates if r.karat != 18] + [rate(9, 18, "240.00")]
    new = price(PriceRequest(karat=18, piece_type="ring"), book, new_rates, now)
    text = T.quote_message(new, lang, ref="Q-2026-0001", piece_type="ring", previous=old)
    allowed = allowed_from_quote(new) | allowed_from_quote(old)
    assert check_text(text, allowed, required=[new.total_low, new.total_high]).ok


def test_over_budget_is_flagged_for_the_jeweller(ctx):
    tight = spec_from(ctx, "18K rose gold ring, under AED 1,000")
    out = call_tool("price_quote", ctx, {"case_id": "c1", "spec": tight})  # custom range 1102.50 - 1606.50
    assert "over_budget" in ctx.session.get(QuoteRow, out.quote_id).flags_json
    assert call_tool("request_approval", ctx, {"quote_id": out.quote_id}).needs_close_look
    mid = spec_from(ctx, "18K rose gold ring, budget AED 1,200")
    out2 = call_tool("price_quote", ctx, {"case_id": "c2", "spec": mid})
    assert "may_exceed_budget" in ctx.session.get(QuoteRow, out2.quote_id).flags_json
    fine = spec_from(ctx, "18K rose gold ring, under AED 9,000")
    out3 = call_tool("price_quote", ctx, {"case_id": "c3", "spec": fine})
    flags = ctx.session.get(QuoteRow, out3.quote_id).flags_json
    assert "over_budget" not in flags and "may_exceed_budget" not in flags
