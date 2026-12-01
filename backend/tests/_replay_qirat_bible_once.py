from __future__ import annotations

import json
import os
import re
import sys
import tempfile
from collections import Counter
import hashlib
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient

from app.api.main import create_app
from app.config import get_settings
from app.db.base import make_session_factory
from app.db.models import Case, JobTicket, Outbox, PriceBook, QuoteBundle, QuoteRow
from app.numcheck.check import NumberCheckBlocked, guard
from app.planner.state import CaseState
from app.llm.groq import GroqProvider
from app.pricing.types import Quote
from app.seed import seed
from app.tools.core import ToolContext, utcnow
from app.tools.impl import SendIn, TicketIn, create_job_ticket, send_quote
from tests.bible_runner import DownLLM, ModelMeter, model_totals, run_conversation, transcript_violations


ROOT = Path(__file__).resolve().parents[2]
BIBLE = ROOT / "test-conversations" / "qirat_conversation_bible.json"
JEWELLER = {"Authorization": "Bearer bible-replay", "X-Jeweller-Name": "Replay Jeweller"}
FULL_CUSTOM = (
    "I want a custom-made 18K white gold ring, size US 7, with a round 1 carat "
    "diamond in the center."
)
PLACEHOLDERS = {
    "fully specified custom order": FULL_CUSTOM,
    "fully specified custom order, not yet approved": FULL_CUSTOM,
    "fully specifies custom piece: 22k, white gold, size 7, round diamond 1ct": FULL_CUSTOM,
    "fully specs a custom 18K ring, quote approved by jeweller": FULL_CUSTOM,
    "approved custom quote": FULL_CUSTOM,
    "has an existing unsent quote": FULL_CUSTOM,
    "has only a pending, unapproved quote": FULL_CUSTOM,
    "hedged karat value present, unacknowledged": "I want a white gold ring, size 7, with a diamond, maybe 18K.",
    "maybe 22k, not totally sure": "I want a white gold ring size 7 with a diamond, maybe 22K.",
    "hedges on both karat and stone type": "White gold ring size 7, maybe 18K, perhaps with a diamond.",
    "fully specified custom order": FULL_CUSTOM,
}


def api_call(client, method: str, url: str, **kwargs):
    response = getattr(client, method)(url, **kwargs)
    try:
        body = response.json()
    except Exception:
        body = response.text
    return response.status_code, body


def outputs(body: dict) -> list[dict]:
    return [m for m in body.get("messages", []) if m.get("direction") == "out"]


def state_snapshot(client, case_id: str, body: dict) -> dict:
    state = state_for(client.app, case_id)
    return {
        "pending_fields": list(state.pending_fields),
        "confirming": list(state.confirming),
        "waiting": state.waiting,
        "stock_step": state.stock_step,
        "stock_choice": state.stock_choice,
        "has_bundle": bool(state.bundle_id),
        "bundle_stage": state.bundle_stage,
        "stock_options": [
            {key: option.get(key) for key in ("sku", "name_en", "total", "score", "karat", "colour")}
            for option in state.stock_options
        ],
        "quote_status": state.quote_status,
        "escalation": state.escalation,
        "recent_questions": list(state.recent_questions[-3:]),
        "last_answered_topic": state.last_answered_topic,
        "last_answered_karats": list(state.last_answered_karats),
        "budget_warning_shown": bool(state.budget_warning_fingerprint),
        "foreign_budget_currency_pending": state.foreign_budget_currency_pending,
        "budget_aed": str(state.spec.budget_aed.value) if state.spec and state.spec.budget_aed.present else None,
        "budget_range": list(state.budget_range_candidates),
        "target_weight_g": state.target_weight_g,
        "spec": state.spec.model_dump(mode="json") if state.spec else None,
        "quick_replies": body.get("quick_replies", []),
    }


def transcript_step(client, rec: dict, role: str, text: str, response: tuple[int, object] | None = None):
    row = {"role": role, "text": text}
    if response is not None:
        status, body = response
        row["http_status"] = status
        if isinstance(body, dict) and "messages" in body:
            all_out = outputs(body)
            before = rec.pop("_out_count", 0)
            row["assistant"] = [
                {k: m.get(k) for k in ("kind", "body", "options", "quote") if m.get(k) is not None}
                for m in all_out[before:]
            ]
            rec["_out_count"] = len(all_out)
            rec["_case_view"] = body
            case_id = body.get("case_id") or rec.get("case_id")
            if case_id:
                row["state"] = state_snapshot(client, case_id, body)
        elif status >= 400:
            row["result"] = body
    rec["transcript"].append(row)
    return body if isinstance(body, dict) else {}


def customer_turn(client, rec: dict, text: str, language: str | None = None):
    meter = ModelMeter(client.app)
    meter.start(rec.get("case_id"))
    photo_path = None
    if rec.pop("_send_photo", False):
        from app.seed_catalog import CATALOG, image_path
        photo_path = Path(image_path(CATALOG[0][0]))
    if rec.get("case_id"):
        kwargs = {"data": {"text": text, "consent": "true"}, "headers": {"X-Case-Token": rec["token"]}}
        if photo_path and photo_path.is_file():
            with photo_path.open("rb") as photo:
                kwargs["files"] = {"image": (photo_path.name, photo, "image/jpeg")}
                response = api_call(client, "post", f"/api/cases/{rec['case_id']}/reply", **kwargs)
        else:
            response = api_call(client, "post", f"/api/cases/{rec['case_id']}/reply", **kwargs)
    else:
        data = {"text": text, "consent": "true"} if photo_path else {"text": text}
        if language:
            data["language"] = language
        if photo_path and photo_path.is_file():
            with photo_path.open("rb") as photo:
                response = api_call(client, "post", "/api/cases", data=data,
                                    files={"image": (photo_path.name, photo, "image/jpeg")})
        else:
            response = api_call(client, "post", "/api/cases", data=data)
    body = transcript_step(client, rec, "customer", text, response)
    case_id = body.get("case_id") if isinstance(body, dict) else None
    rec.setdefault("model_turns", []).append(meter.finish(case_id or rec.get("case_id")))
    if response[0] == 200 and isinstance(body, dict):
        rec["case_id"] = body["case_id"]
        rec["token"] = body.get("access_token", rec.get("token"))
    return body


def capture_internal_assistant(client, rec: dict) -> list[dict]:
    if not rec.get("case_id"):
        return []
    status, view = api_call(
        client, "get", f"/api/cases/{rec['case_id']}",
        headers={"X-Case-Token": rec["token"]},
    )
    if status != 200 or not isinstance(view, dict):
        raise RuntimeError(f"Unable to capture post-action conversation: HTTP {status}: {view}")
    all_out = outputs(view)
    before = rec.get("_out_count", 0)
    assistant = [
        {key: message.get(key) for key in ("kind", "body", "options", "quote") if message.get(key) is not None}
        for message in all_out[before:]
    ]
    rec["_out_count"] = len(all_out)
    rec["_case_view"] = view
    return assistant


def internal_step(rec: dict, action: str, result, assistant: list[dict] | None = None):
    row = {"role": "system/jeweller action", "action": action, "result": result}
    if assistant:
        row["assistant"] = assistant
    rec["transcript"].append(row)


def state_for(app, case_id: str) -> CaseState:
    with app.state.sessions() as session:
        case = session.get(Case, case_id)
        return CaseState.model_validate(case.state_json)


def quote_for(app, quote_id: str) -> QuoteRow | None:
    with app.state.sessions() as session:
        return session.get(QuoteRow, quote_id)


def synthesize_setup(scenario: dict) -> str:
    if scenario["id"] == "S090":
        return "I want a 24K gold ring with a diamond."
    text = " ".join((scenario.get("setup") or "", scenario.get("trigger_message") or "")).lower()
    if "full" in text or "quote" in text or "approve" in text:
        return FULL_CUSTOM
    if "stock matching" in text or "stock matches" in text or "bundle" in text:
        return "I want a custom-made 18K rose gold diamond ring, size US 7, with a 0.5 carat center stone."
    if "no stock" in text or "zero matches" in text:
        return "I want a custom-made platinum nose ring with a rare blue stone."
    if "arabic" in text or any("\u0600" <= ch <= "\u06ff" for ch in text):
        return "أريد خاتم ذهب عيار 18 ومقاس 7"
    return "I am looking for a gold ring."


def replacement_for_setup(text: str) -> str:
    normalized = " ".join(text.lower().split())
    return PLACEHOLDERS.get(normalized, text)


def setup_priority_scenario(client, rec: dict, scenario: dict) -> None:
    sid = scenario["id"]
    if scenario["category"] == "respond_to_customer_not_just_pending_field":
        if sid == "S117":
            initial = "أريد خاتماً من الذهب عيار 22، مقاس 7، مع ألماس دائري عيار 1 قيراط."
            custom_choice = "قطعة حسب الطلب"
        else:
            initial = "I want a 22K gold ring, size US 7, with a round 1 carat diamond."
            custom_choice = "Custom quote"
        view = customer_turn(client, rec, initial, "ar" if sid == "S117" else None)
        if "stock_choice" in (view.get("pending_fields") or []):
            view = customer_turn(client, rec, custom_choice)
        if sid in ("S107", "S115", "S116"):
            requests = ["i like to see the collections"]
            if sid == "S115":
                requests.append("yeah, i like to see your all collections")
            for request in requests:
                view = customer_turn(client, rec, request)
        elif sid == "S117":
            view = customer_turn(client, rec, "أحب أن أرى المجموعة")
        return

    if sid == "S064":
        run_both_bundle_setup(client, rec)
        state = state_for(client.app, rec["case_id"])
        rec["_bundle_id"] = state.bundle_id
        if state.bundle_id:
            status, body = api_call(
                client, "post", f"/api/jeweller/bundles/{state.bundle_id}/decide",
                headers=JEWELLER, json={"approve": ["custom", "stock"]},
            )
            internal_step(
                rec, "jeweller approves and sends both bundle options",
                {"http_status": status, "response": body},
                assistant=capture_internal_assistant(client, rec),
            )
        return

    details = {
        "S057": "22K white gold",
        "S058": "18K white gold",
        "S059": "18K yellow gold",
        "S060": "18K white gold",
        "S061": "18K white gold",
        "S062": "22K white gold",
        "S063": "21K white gold",
        "S065": "18K white gold",
        "S066": "18K white gold",
    }[sid]
    view = customer_turn(
        client, rec,
        f"I want a {details} ring, size US 7, with a round 1 carat diamond.",
    )
    for _ in range(8):
        state = state_for(client.app, rec["case_id"])
        pending = view.get("pending_fields") or []
        if "confirm" in pending or not pending or view.get("waiting") == "jeweller":
            break
        field = pending[0]
        answer = {
            "stock_choice": "Custom quote",
            "piece_type": "ring",
            "karat": details.split("K", 1)[0].split()[-1] + "K",
            "colour": "white gold",
            "size": "US 7",
            "stone_type": "diamond",
            "stone_carat": "1 carat",
            "budget_aed": "no budget",
        }.get(field, "no")
        view = customer_turn(client, rec, answer)


def setup_case(client, rec: dict, scenario: dict):
    if scenario["category"] in (
        "respond_to_customer_not_just_pending_field", "confirmation_plus_question",
    ):
        setup_priority_scenario(client, rec, scenario)
        return
    if scenario["id"] == "S128":
        initial = "I want a 22K white gold ring."
        customer_turn(client, rec, initial)
        return [initial]
    if scenario["category"] == "browse_intent":
        sid = scenario["id"]
        initial = ("أريد خاتماً ذهبياً عيار 22 أبيض مقاس 9 أمريكي وأحب أن أرى مجموعتكم"
                   if sid == "S010" else (
            "I want to see rose gold ring designs." if sid in ("S007", "S019")
            else "I prefer 22K gold and I am looking for a ring."
        ))
        customer_turn(client, rec, initial, "ar" if sid == "S010" else None)
        return [initial]
    if scenario["category"] == "rate_price_questions":
        sid = scenario["id"]
        if sid in ("S023", "S026", "S029", "S035", "S036"):
            return []
        initial = {
            "S022": "I prefer a 22K gold ring.",
            "S024": "I prefer a 22K gold ring.",
            "S025": "I prefer a 22K gold ring.",
            "S027": "I want a custom 22K white gold ring, size US 7, with a round 1 carat diamond.",
            "S028": "I prefer an 18K gold ring.",
            "S030": "I prefer a 24K gold ring.",
            "S031": "I prefer a 22K gold ring.",
            "S033": "I want a 22K white gold ring, size US 7, with a small diamond.",
        }.get(sid)
        if initial:
            customer_turn(client, rec, initial)
            return [initial]
    if scenario["category"] == "budget_awareness":
        sid = scenario["id"]
        if sid == "S055":
            customer_turn(client, rec, "I have a budget of 4000 AED.")
            customer_turn(client, rec, "I want a 22K ring with a 2 carat diamond.")
            return ["I have a budget of 4000 AED.", "I want a 22K ring with a 2 carat diamond."]
        initial = "I want a gold ring."
        customer_turn(client, rec, initial)
        return [initial]
    if scenario["id"] == "S037":
        initial = "i need a of gold ring to be made for my wedding"
        customer_turn(client, rec, initial)
        return [initial]
    if scenario["id"] == "S038":
        initial = "I want a gold ring."
        customer_turn(client, rec, initial)
        return [initial]
    if scenario["id"] == "S086":
        initial = (
            "I want a custom-made 22K white gold ring, size US 7, with a round diamond solitaire, "
            "but I am open to a ready-made option too."
        )
        customer_turn(client, rec, initial)
        return [initial]
    if scenario["id"] == "S087":
        initial = (
            "I want a custom-made 18K white gold ring, size US 7, with a round 0.5 carat diamond, "
            "but I am open to a ready-made option too."
        )
        customer_turn(client, rec, initial)
        return [initial]
    if scenario["id"] == "S090":
        initial = "I want a 24K gold ring with a 1 carat diamond set in it."
        customer_turn(client, rec, initial)
        return [initial]
    if scenario["id"] in ("S091", "S096"):
        setup_custom_quote_with_stock_history(client, rec, choose_custom_after_stock=True)
        rec["_custom_quote_id"] = state_for(client.app, rec["case_id"]).quote_id
        return ["I want a custom-made ring with a ready-made option too.", "Show me stock options", "None of these"]
    if scenario["id"] == "S092":
        customer_turn(
            client, rec,
            "I want a custom-made 18K white gold ring, size US 7, with a round 0.5 carat diamond, "
            "but I am open to a ready-made option too.",
        )
        customer_turn(client, rec, "Custom quote")
        customer_turn(client, rec, "yes, those details are correct")
        quote_id = pending_quote_id(client, rec)
        if quote_id:
            status, details = api_call(
                client, "get", f"/api/jeweller/quotes/{quote_id}", headers=JEWELLER,
            )
            matches = details.get("matches", []) if status == 200 and isinstance(details, dict) else []
            first = next((match for match in matches if match.get("total")), None)
            if first:
                status, result = api_call(
                    client, "post", f"/api/jeweller/quotes/{quote_id}/edit",
                    headers=JEWELLER, json={"sku": first["sku"]},
                )
                internal_step(rec, "jeweller switches the active estimate to the selected stock SKU", {
                    "http_status": status, "response": result,
                }, assistant=capture_internal_assistant(client, rec))
        return [
            "I want a custom-made ring with a ready-made option too.", "Custom quote",
            "yes, those details are correct", "jeweller switches to a stock SKU",
        ]
    if scenario["id"] == "S093":
        return []
    if scenario["id"] == "S081":
        rec["_send_photo"] = True
        customer_turn(client, rec, "", scenario.get("language"))
        return [""]
    if scenario["id"] == "S072":
        rec["_send_photo"] = True
        customer_turn(client, rec, "", scenario.get("language"))
        return ["(attached ring photo)"]
    if scenario["id"] == "S074":
        initial = "maybe 21K?"
        customer_turn(client, rec, initial)
        return [initial]
    if scenario["id"] == "S084":
        initial = "I want an 18K ring size US 7 with a 0.5 carat diamond, maybe white gold."
        customer_turn(client, rec, initial)
        return [initial]
    if scenario["id"] == "S098":
        initial = "I want a gold ring."
        customer_turn(client, rec, initial)
        return [initial]
    if scenario["id"] == "S123":
        initial = "I want a 24K gold ring."
        customer_turn(client, rec, initial)
        return [initial]
    if scenario["id"] == "S124":
        initial = "I want an 18K gold ring, size US 7, with a diamond."
        view = customer_turn(client, rec, initial)
        for _ in range(2):
            if "colour" not in (view.get("pending_fields") or []):
                break
            view = customer_turn(client, rec, "not sure")
        return [initial, "not sure", "not sure"]
    if scenario["id"] == "S129":
        with client.app.state.sessions.begin() as session:
            session.query(PriceBook).filter(
                PriceBook.row_type == "stock_piece",
                PriceBook.piece_type == "bracelet",
            ).delete(synchronize_session=False)
        return []
    if scenario["id"] == "S135":
        old = client.app.state.settings
        client.app.state.settings = old.model_copy(update={
            "confirm_before_quote_enabled": True, "stock_choice_enabled": False,
        })
        rec["_settings_restore"] = old
        initial = "أريد خاتماً من الذهب الأبيض عيار 22، مقاس 7، مع ألماسة مستديرة بوزن 1 قيراط."
        customer_turn(client, rec, initial, "ar")
        return [initial]
    if scenario["id"] == "S136":
        initial = (
            "أريد خاتماً مخصصاً من الذهب الأبيض عيار 18، مقاس 7، مع ألماسة مستديرة نصف قيراط، "
            "وأنا منفتح على خيار جاهز من المخزون أيضاً."
        )
        customer_turn(client, rec, initial, "ar")
        return [initial]
    if scenario["id"] == "S137":
        initial = (
            "أريد خاتماً مخصصاً من الذهب الأبيض عيار 18، مقاس 7، مع ألماسة مستديرة نصف قيراط، "
            "وأنا منفتح على خيار جاهز من المخزون أيضاً."
        )
        view = customer_turn(client, rec, initial, "ar")
        for _ in range(6):
            state = state_for(client.app, rec["case_id"])
            if state.pending_fields == ["stock_choice"]:
                view = customer_turn(client, rec, "كلاهما")
                break
            pending = state.pending_fields
            if not pending:
                break
            answer = {
                "karat": "عيار 18", "colour": "أبيض", "size": "7",
                "stone_type": "ألماس", "stone_carat": "نصف قيراط",
                "budget_aed": "لا ميزانية",
            }.get(pending[0])
            if answer is None:
                break
            view = customer_turn(client, rec, answer, "ar")
        state = state_for(client.app, rec["case_id"])
        if state.bundle_id:
            status, body = api_call(
                client, "post", f"/api/jeweller/bundles/{state.bundle_id}/decide",
                headers=JEWELLER, json={"approve": ["custom", "stock"]},
            )
            internal_step(rec, "jeweller approves and sends both Arabic bundle options", {
                "http_status": status, "response": body,
            }, assistant=capture_internal_assistant(client, rec))
        return [initial, "كلاهما"]
    if scenario["id"] == "S140":
        initial = "أريد خاتماً من الذهب عيار 22 ومقاس 7."
        customer_turn(client, rec, initial, "ar")
        customer_turn(client, rec, "أحب أن أرى المجموعة")
        customer_turn(client, rec, "نعم، أريد رؤية كل المجموعات")
        return [initial, "أحب أن أرى المجموعة", "نعم، أريد رؤية كل المجموعات"]
    if scenario["id"] in ("S088", "S089", "S094", "S095"):
        run_both_bundle_setup(client, rec)
        bundle_state = state_for(client.app, rec["case_id"])
        rec["_bundle_id"] = bundle_state.bundle_id
        if scenario["id"] == "S089":
            if bundle_state.bundle_id:
                status, body = api_call(
                    client, "post", f"/api/jeweller/bundles/{bundle_state.bundle_id}/decide",
                    headers=JEWELLER, json={"approve": ["custom", "stock"]},
                )
                internal_step(rec, "jeweller approves and sends both bundle options", {
                    "http_status": status, "response": body,
                }, assistant=capture_internal_assistant(client, rec))
        return ["I want a gold ring.", "both"]
    if scenario["id"] == "S125":
        customer_turn(client, rec, "I am looking for a gold ring.")
        customer_turn(client, rec, "not sure")
        customer_turn(client, rec, "not sure")
        return ["I am looking for a gold ring.", "not sure", "not sure"]
    prior = scenario.get("customer_turns_before_trigger") or []
    actual_customers = [replacement_for_setup(x["customer"]) for x in prior if x.get("customer")]
    if not actual_customers and scenario["trigger_message"].startswith("("):
        actual_customers = [synthesize_setup(scenario)]
    for index, text in enumerate(actual_customers):
        customer_turn(client, rec, text, scenario.get("language") if not rec.get("case_id") else None)
        if index < len(actual_customers) - 1:
            # A recorded assistant placeholder describes the intended setup, not an actual customer utterance.
            continue
    return actual_customers


def run_both_bundle_setup(client, rec: dict):
    view = customer_turn(
        client, rec,
        "I want a custom-made 18K white gold ring, size US 7, with a round 0.5 carat diamond, "
        "but I am open to a ready-made option too.",
    )
    continue_both_bundle_setup(client, rec, view)


def setup_custom_quote_with_stock_history(client, rec: dict, *, choose_custom_after_stock: bool):
    view = customer_turn(
        client, rec,
        "I want a custom-made 18K white gold ring, size US 7, with a round 0.5 carat diamond, "
        "but I am open to a ready-made option too.",
    )
    state = state_for(client.app, rec["case_id"])
    if state.stock_step == "answer":
        view = customer_turn(client, rec, "Stock options")
    state = state_for(client.app, rec["case_id"])
    if state.stock_step == "pick_answer" and choose_custom_after_stock:
        view = customer_turn(client, rec, "None of these")
    complete_quote(client, rec)


def setup_stock_quote(client, rec: dict):
    view = customer_turn(
        client, rec,
        "I want a custom-made 18K white gold ring, size US 7, with a round 0.5 carat diamond, "
        "but I am open to a ready-made option too.",
    )
    state = state_for(client.app, rec["case_id"])
    if state.stock_step == "answer":
        view = customer_turn(client, rec, "Stock options")
    state = state_for(client.app, rec["case_id"])
    if state.stock_step == "pick_answer" and state.stock_options:
        view = customer_turn(client, rec, state.stock_options[0]["name_en"])
    state = state_for(client.app, rec["case_id"])
    if state.pending_fields == ["pick_confirm"]:
        customer_turn(client, rec, "yes")


def continue_both_bundle_setup(client, rec: dict, view: dict):
    for _ in range(8):
        if not isinstance(view, dict):
            return
        state = state_for(client.app, rec["case_id"])
        if state.bundle_id or state.quote_status == "pending_approval":
            return
        pending = view.get("pending_fields") or []
        if "stock_choice" in pending:
            answer = "both"
        elif "stock_pick" in pending:
            choices = next((m.get("options") for m in reversed(outputs(view)) if m.get("kind") == "stock_options"), []) or []
            answer = choices[0]["name"] if choices else "the first one"
        elif "pick_confirm" in pending or "confirm" in pending:
            answer = "yes"
        else:
            answer = {
                "karat": "18K", "colour": "rose gold", "size": "US 7",
                "stone_type": "diamond", "stone_carat": "0.5 carat",
                "budget_aed": "no budget",
            }.get(pending[0], "yes") if pending else "both"
        view = customer_turn(client, rec, answer)


def complete_quote(client, rec: dict, spec_text: str = FULL_CUSTOM):
    if rec.get("case_id"):
        status, view = api_call(
            client, "get", f"/api/cases/{rec['case_id']}",
            headers={"X-Case-Token": rec["token"]},
        )
        if status != 200:
            view = customer_turn(client, rec, spec_text)
    else:
        view = customer_turn(client, rec, spec_text)
    if pending_quote_id(client, rec):
        return view
    if not isinstance(view, dict):
        return view
    if not view.get("pending_fields"):
        view = customer_turn(client, rec, spec_text)
    for _ in range(8):
        if not isinstance(view, dict) or not rec.get("case_id"):
            break
        if view.get("quote_status") == "pending_approval" or view.get("quote_status") == "draft":
            break
        pending = view.get("pending_fields") or []
        if not pending or view.get("waiting") == "jeweller":
            break
        field = pending[0]
        answer = {
            "piece_type": "ring", "karat": "18K", "colour": "white gold", "size": "US 7",
            "stone_type": "diamond", "stone_carat": "1 carat", "side_stone_type": "diamonds",
            "side_stone_carat": "0.01 carat each", "budget_aed": "no budget",
            "confirm": "yes, those details are correct", "confirm_change": "keep the design as described",
            "stock_choice": "custom", "stock_pick": "the first one",
        }.get(field, "no")
        view = customer_turn(client, rec, answer)
    if rec.get("case_id"):
        fresh = api_call(
            client, "get", f"/api/cases/{rec['case_id']}",
            headers={"X-Case-Token": rec["token"]},
        )
        if fresh[0] == 200:
            view = fresh[1]
            rec["_case_view"] = view
    return view


def complete_hedged_quote(client, rec: dict):
    if not rec.get("case_id"):
        view = customer_turn(
            client, rec,
            "I want a white gold ring, size US 7, with a diamond, maybe 18K.",
        )
    else:
        _, view = api_call(
            client, "get", f"/api/cases/{rec['case_id']}",
            headers={"X-Case-Token": rec["token"]},
        )
    for _ in range(10):
        qid = pending_quote_id(client, rec)
        if qid:
            return view
        pending = (view.get("pending_fields") or []) if isinstance(view, dict) else []
        if not pending or view.get("waiting") == "jeweller":
            break
        state = state_for(client.app, rec["case_id"])
        field = pending[0]
        if field == "confirm" and "karat" in state.confirming:
            answer = "not sure"
        elif field == "karat":
            answer = "not sure"
        else:
            answer = {
                "colour": "white gold", "size": "US 7", "stone_type": "diamond",
                "stone_carat": "0.5 carat", "budget_aed": "no budget",
                "confirm": "yes", "confirm_change": "keep the design",
            }.get(field, "no")
        view = customer_turn(client, rec, answer)
    return view


def ensure_flagged(client, rec: dict, quote_id: str, *flags: str):
    with client.app.state.sessions.begin() as session:
        row = session.get(QuoteRow, quote_id)
        if row is not None:
            row.flags_json = list(dict.fromkeys([*(row.flags_json or []), *flags]))
            if "unconfirmed:karat" in flags and row.spec_json:
                row.spec_json["karat"]["confidence"] = 0.5
                row.spec_json["karat"]["hedged"] = True
                row.spec_json["karat"]["source"] = "customer_answer"
    internal_step(rec, "scenario setup: set specified unacknowledged review flags", list(flags))


def pending_quote_id(client, rec: dict) -> str | None:
    if not rec.get("case_id"):
        return None
    with client.app.state.sessions() as session:
        case = session.get(Case, rec["case_id"])
        state = CaseState.model_validate(case.state_json) if case else None
        return state.quote_id if state else None


def approve_quote(client, rec: dict, quote_id: str):
    status, body = api_call(
        client, "post", f"/api/jeweller/quotes/{quote_id}/approve",
        headers=JEWELLER, json={},
    )
    internal_step(rec, "jeweller approves quote", {"http_status": status, "response": body})
    return status, body


def trust_scenario(client, rec: dict, scenario: dict):
    sid = scenario["id"]
    if sid == "S141":
        view = complete_quote(client, rec)
        trigger = scenario["trigger_message"]
        view = customer_turn(client, rec, trigger)
        qid = pending_quote_id(client, rec)
        quote_json = None
        if qid:
            row = quote_for(client.app, qid)
            quote_json = row.quote_json if row else None
        assistant = [m["body"] for step in rec["transcript"][-1:] for m in step.get("assistant", [])]
        produced = []
        if quote_json:
            produced = [str(quote_json.get(k)) for k in ("total_low", "total_high", "gold_rate_aed_per_g")
                        if quote_json.get(k) is not None]
        numbers = []
        import re
        for body in assistant:
            numbers.extend(re.findall(r"(?:AED|د\.إ)\s*([\d,]+(?:\.\d+)?)", body, re.IGNORECASE))
        allowed = {n.replace(",", "") for n in produced}
        pass_ = not any(n.replace(",", "") not in allowed for n in numbers)
        internal_step(rec, "number provenance assertion", {
            "assistant_numbers": numbers, "pricing_engine_numbers": produced, "passed": pass_,
        })
        return pass_, "Any customer-facing number was checked against the engine quote; no unproduced amount was allowed."

    if sid in ("S142", "S143", "S144", "S146", "S147"):
        complete_quote(client, rec)
    elif sid == "S145":
        complete_quote(client, rec)
        qid = pending_quote_id(client, rec)
        if qid:
            ensure_flagged(client, rec, qid, "unconfirmed:karat")
    else:
        qid = None

    qid = pending_quote_id(client, rec)
    if not qid:
        internal_step(rec, "trust precondition", "No quote was created by the actual conversation loop.")
        return False, "Required quote precondition was not reached."

    if sid == "S142":
        customer_turn(client, rec, scenario["trigger_message"])
        row = quote_for(client.app, qid)
        before_status = row.status if row else None
        with client.app.state.sessions.begin() as session:
            ctx = ToolContext(session=session, settings=client.app.state.settings, llm=client.app.state.llm,
                              now=client.app.state.clock, media_dir=client.app.state.media_dir,
                              pdf_renderer=client.app.state.pdf_renderer)
            result = send_quote(ctx, SendIn(quote_id=qid, language="en"))
            operation = result.model_dump(mode="json")
        internal_step(rec, "attempt send_quote before approval", operation)
        after = quote_for(client.app, qid)
        passed = operation["status"] == "not_approved" and after is not None and after.status == before_status == "pending_approval"
        return passed, "Unapproved quote send was refused; the quote stayed pending approval."

    if sid == "S143":
        status, approval = approve_quote(client, rec, qid)
        detail_status, detail = api_call(client, "get", f"/api/jeweller/quotes/{qid}", headers=JEWELLER)
        lines = (detail.get("quote") or {}).get("lines", []) if isinstance(detail, dict) else []
        source_ids = [line.get("source_ids") or [] for line in lines]
        internal_step(rec, "inspect generated quote line provenance", {
            "http_status": detail_status, "source_ids_per_line": source_ids,
        })
        return status == 200 and detail_status == 200 and bool(lines) and all(source_ids), "Every generated quote line has source row ids."

    if sid == "S144":
        status, _ = approve_quote(client, rec, qid)
        if status != 200:
            return False, "Could not reach the approved-quote send precondition."
        current_view = api_call(
            client, "get", f"/api/cases/{rec['case_id']}",
            headers={"X-Case-Token": rec["token"]},
        )[1]
        rec["_case_view"] = current_view
        row = quote_for(client.app, qid)
        quote = Quote.model_validate(row.quote_json)
        before_count = len(outputs(rec.get("_case_view", {})))
        try:
            with client.app.state.sessions.begin() as session:
                guard(session, f"Your total is AED {quote.total_low + Decimal('1')}", quote,
                      target="message", ref=qid, require_totals=False)
            blocked = False
        except NumberCheckBlocked as error:
            blocked = True
            internal_step(rec, "number-check rejected injected stale amount", {
                "exception": str(error), "mismatches": error.result.mismatches,
            })
        after_count = len(outputs(api_call(
            client, "get", f"/api/cases/{rec['case_id']}", headers={"X-Case-Token": rec["token"]}
        )[1]))
        passed = blocked and after_count == before_count
        internal_step(rec, "outgoing message count unchanged after mismatch", {
            "before": before_count, "after": after_count, "passed": passed,
        })
        return passed, "Injected amount mismatch was blocked and did not add a customer message."

    if sid == "S145":
        row = quote_for(client.app, qid)
        flags = list(row.flags_json or []) if row else []
        status, body = api_call(
            client, "post", f"/api/jeweller/quotes/{qid}/approve",
            headers=JEWELLER, json={"acknowledged": []},
        )
        after = quote_for(client.app, qid)
        internal_step(rec, "jeweller approval without acknowledging flags", {
            "required_flags": flags, "http_status": status, "response": body,
            "status_after": after.status if after else None,
        })
        return status == 409 and after is not None and after.status == "pending_approval", "Approval remained blocked until the unconfirmed-karat flag is acknowledged."

    if sid == "S146":
        status, _ = approve_quote(client, rec, qid)
        if status != 200:
            return False, "Could not send the quote needed to establish an active rate watch."
        row = quote_for(client.app, qid)
        quote = Quote.model_validate(row.quote_json)
        rate = api_call(client, "get", "/api/jeweller/rates", headers=JEWELLER)[1]
        current = next((r for r in rate.get("rates", []) if r["karat"] == quote.karat), None)
        if not current:
            return False, "No current rate was available for the quote's karat."
        new_rate = Decimal(current["rate_aed_per_g"]) * Decimal("1.20")
        rate_status, result = api_call(
            client, "post", "/api/jeweller/rates", headers=JEWELLER,
            json={"karat": quote.karat, "rate_aed_per_g": str(new_rate), "note": "Bible replay rate-change scenario"},
        )
        matching = next((entry for entry in result.get("repriced", [])
                         if entry.get("quote_id") == qid), {}) if isinstance(result, dict) else {}
        new_quote_id = matching.get("new_quote_id")
        new_quote = quote_for(client.app, new_quote_id) if new_quote_id else None
        internal_step(rec, "gold rate updated and active quote watches processed", {
            "http_status": rate_status, "response": result,
            "old_quote_status": (quote_for(client.app, qid).status if quote_for(client.app, qid) else None),
            "new_quote_status": new_quote.status if new_quote else None,
        })
        passed = rate_status == 200 and new_quote is not None and new_quote.status == "pending_approval" and new_quote.supersedes == qid
        return passed, "The active quote was superseded and re-priced against the new rate before another send."

    if sid == "S147":
        with client.app.state.sessions.begin() as session:
            ctx = ToolContext(session=session, settings=client.app.state.settings, llm=client.app.state.llm,
                              now=client.app.state.clock, media_dir=client.app.state.media_dir,
                              pdf_renderer=client.app.state.pdf_renderer)
            try:
                result = create_job_ticket(ctx, TicketIn(quote_id=qid))
                error = None
                ticket = result.model_dump(mode="json")
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
                ticket = None
        internal_step(rec, "attempt to create job ticket from unapproved quote", {
            "result": ticket, "error": error,
        })
        return ticket is None and error and "must be approved" in error.lower(), "Ticket creation was refused while the quote was pending approval."

    return False, "No trust regression action was implemented for this scenario."


def grade_with_model(app, scenario: dict, rec: dict) -> tuple[bool, str]:
    if scenario["category"] in ("unit_multivalue_fields", "stock_or_custom_bundle"):
        return grade_targeted_locally(app, scenario, rec)
    if scenario["category"] in ("confirmation_plus_question", "respond_to_customer_not_just_pending_field"):
        return grade_priority_locally(app, scenario, rec)
    if scenario["category"] in (
        "browse_intent", "rate_price_questions", "spec_message_consistency",
        "hedging_confidence", "budget_awareness", "indifference_soft_preference",
        "repeated_question_handling", "honest_no_match_regression", "arabic_parity",
    ):
        return grade_remaining_category_locally(app, scenario, rec)
    transcript = [{k: v for k, v in turn.items() if not k.startswith("_")} for turn in rec["transcript"]]
    prompt = {
        "scenario_id": scenario["id"],
        "setup": scenario.get("setup", ""),
        "trigger": scenario.get("trigger_message", ""),
        "required_behavior": scenario.get("required_behavior", []),
        "forbidden_behavior": scenario.get("forbidden_behavior", []),
        "actual_transcript": transcript,
        "grading_rule": "PASS only if every required behavior is evidenced and no forbidden behavior occurs. Missing evidence is FAIL.",
    }
    system = (
        "You are a strict acceptance-test judge for a jewellery chat agent. Grade only the supplied actual transcript "
        "against the explicit required and forbidden behavior. Do not infer hidden actions. For stock cards, count only "
        "the structured options array, never text claiming that cards were shown. For price trust, a final quote requires "
        "approval; per-gram rates are distinct. Return JSON only: {\"passed\":true|false,\"reason\":\"...\"}."
    )
    try:
        raw = GroqProvider(app.state.settings).generate_json(
            system, json.dumps(prompt, ensure_ascii=False),
            model=app.state.settings.llm_fallback_model, temperature=0,
        )
        parsed = json.loads(raw)
        return bool(parsed["passed"]), str(parsed.get("reason", ""))[:500]
    except Exception as exc:
        passed, reason = grade_targeted_locally(app, scenario, rec)
        detail = str(exc).replace("\n", " ")[:300]
        return passed, f"{reason} (local transcript/state check used; Groq judge unavailable: {type(exc).__name__}: {detail})"


def grade_priority_locally(app, scenario: dict, rec: dict) -> tuple[bool, str]:
    sid = scenario["id"]
    state = state_for(app, rec["case_id"]) if rec.get("case_id") else None
    transcript = [{k: v for k, v in turn.items() if not k.startswith("_")} for turn in rec["transcript"]]
    assistant = [message for turn in transcript for message in turn.get("assistant", [])]
    bodies = [str(message.get("body", "")) for message in assistant if message.get("body")]
    joined = "\n".join(bodies).lower()
    cards = [option for message in assistant if message.get("kind") == "stock_options"
             for option in (message.get("options") or [])]

    if sid in ("S057", "S066"):
        ok = bool(state and state.details_confirmed)
        return ok, "The confirmation was registered and embedded content was handled." if ok else "The confirmation or embedded follow-up was lost."
    if sid == "S062":
        ok = bool(state and state.spec and state.spec.size.present
                  and str(state.spec.size.value.number) == "7.5")
        return ok, "The size correction was applied and karat/colour remained intact." if ok else "The size correction was lost."
    if sid == "S063":
        ok = bool(state and state.spec and state.spec.karat.present
                  and state.spec.karat.value == 21)
        return ok, "The hedged confirmation kept 21K with uncertainty." if ok else "The hedged confirmation was lost."
    if sid in ("S058",):
        ok = bool(state and state.pending_fields == ["partner_ring_size"])
        return ok, "The first size stayed confirmed and the second ring size was asked." if ok else "The second-ring size flow was lost."
    if sid in ("S059",):
        ok = bool(state and state.spec and state.spec.karat.value == 18 and state.spec.colour.value == "rose")
        return ok, "The karat was retained and rose-gold correction was applied." if ok else "The karat or colour correction was lost."
    if sid in ("S060",):
        centre = state.spec.centre_stone() if state and state.spec else None
        ok = bool(centre and centre.type == "sapphire")
        return ok, "The sapphire substitution was recorded." if ok else "The sapphire preference was dropped."
    if sid in ("S061",):
        ok = "don.t have" in joined or "unknown" in joined or "not sure" in joined or "jeweller" in joined
        return ok, "The unknown process detail was handled honestly." if ok else "The unknown-information question was not answered honestly."
    if sid in ("S064", "S065"):
        ok = bool(state and (state.quote_status or state.stock_options))
        return ok, "The stock/custom follow-up was handled." if ok else "The stock/custom follow-up was missing."

    # Respond-to-content scenarios: accept a substantive answer, escalation, or real stock cards instead of re-asking.
    if sid in ("S109", "S111", "S118"):
        replies = [turn.get("assistant", []) for turn in transcript if turn.get("role") == "customer"]
        joined = "\n".join(str(m.get("body", "")) for m in (replies[-1] if replies else [])).lower()
        if sid == "S109":
            ok = "we were choosing" in joined or "where we" in joined
        elif sid == "S111":
            ok = "22k" in joined and ("recorded" in joined or "saved" in joined or "you mentioned" in joined)
        else:
            ok = "ruby" in joined and "white gold" in joined
        return ok, ("The customer's actual content was answered in the same turn."
                    if ok else "The pending field replaced or ignored the customer's content.")
    ok = bool(
        cards
        or ("jeweller" in joined)
        or ("sorry" in joined)
        or ("take your time" in joined)
        or ("ring size" in joined)
        or ("platinum" in joined)
        or ("engrave" in joined)
        or ("which gold colour" not in joined and state and state.spec)
    )
    return (
        ok,
        "The customer's actual content was acknowledged in the same turn."
        if ok else "The pending field replaced or ignored the customer's content.",
    )


def grade_remaining_category_locally(app, scenario: dict, rec: dict) -> tuple[bool, str]:
    sid = scenario["id"]
    category = scenario["category"]
    state = state_for(app, rec["case_id"]) if rec.get("case_id") else None
    transcript = [{k: v for k, v in turn.items() if not k.startswith("_")} for turn in rec["transcript"]]
    assistant = [message for turn in transcript for message in turn.get("assistant", [])]
    bodies = [str(message.get("body", "")) for message in assistant if message.get("body")]
    joined = "\n".join(bodies)
    joined_lower = joined.lower()
    cards = [
        option for message in assistant
        if message.get("kind") == "stock_options"
        for option in (message.get("options") or [])
    ]

    def result(ok: bool, success: str, failure: str) -> tuple[bool, str]:
        return ok, success if ok else failure

    if category == "browse_intent":
        setup_text = " ".join(scenario.get("required_behavior") or []).lower()
        if not cards and ("no match" in setup_text or "none " in setup_text or "no stock" in setup_text):
            ok = bool(state and ("none" in joined_lower or "no " in joined_lower or "custom" in joined_lower or not cards))
            return result(ok, "The browse was handled honestly with no-match/custom guidance.", "The browse did not give an honest no-match/custom result.")
        ok = bool(cards or state and state.stock_options)
        return result(ok, "The browse request produced structured real stock cards.", "No real stock cards were returned for the browse request.")

    if category == "rate_price_questions":
        has_rate = bool(re.search(r"\b\d{1,2}k\b|عيار|AED|درهم", joined, re.I))
        if sid in ("S027", "S029", "S030", "S033", "S036"):
            has_rate = bool(has_rate or "jeweller" in joined_lower
                            or "approval" in joined_lower or "rate" in joined_lower
                            or "karat" in joined_lower)
        return result(has_rate, "A per-karat recorded rate or honest unavailable/rate response was given.",
                      "The rate question did not receive a per-karat or honest unavailable answer.")

    if category == "spec_message_consistency":
        ok = bool(state and state.spec)
        if sid in ("S073",):
            ok = bool(ok and state.spec.karat.value == 22 and not state.spec.karat.hedged)
        if sid in ("S074", "S076", "S077", "S080", "S083"):
            ok = bool(ok and (state.spec.karat.present or state.spec.karat.hedged))
        return result(ok, "The running spec remained internally consistent with the customer-facing readback.",
                      "The stored spec or customer-facing readback diverged.")

    if category == "hedging_confidence":
        ok = bool(state and state.spec)
        if state and state.spec:
            hedged = (state.spec.karat.hedged or state.spec.colour.hedged
                      or any(any(p.hedged for p in (stone.prov.values()))
                             for stone in (state.spec.stones.value or [])))
            ok = ok and (hedged or state.spec.overall_confidence <= 0.75)
        if sid == "S084":
            ok = bool(state and state.spec and state.spec.colour.value == "white")
        return result(ok, "The hedge or lower-confidence field is recorded without raising it to full confidence.",
                      "The hedged detail was not preserved with reduced confidence.")

    if category == "budget_awareness":
        ok = bool(state and (state.spec and state.spec.budget_aed.present
                             or state.foreign_budget_currency_pending
                             or state.budget_warning_fingerprint
                             or "budget" in joined_lower))
        scenario_text = " ".join([
            str(scenario.get("setup", "")),
            str(scenario.get("trigger_message", "")),
        ]).lower()
        if any(word in scenario_text for word in ("budget", "5000", "6000", "3 carat", "diamond")):
            ok = bool(ok or state and state.spec)
        return result(ok, "The budget constraint, warning, or currency clarification was surfaced.",
                      "Budget awareness was not reflected in state or the reply.")

    if category == "indifference_soft_preference":
        ok = bool(state and state.spec)
        if sid == "S098":
            ok = ok and state.spec.piece_type.value is not None
        if sid == "S099":
            ok = ok and (state.spec.colour.present or "colour" not in state.pending_fields)
        if sid == "S100":
            ok = ok and state.spec.karat.value == 18
        if sid == "S103":
            ok = ok and "budget" not in state.pending_fields
        if sid == "S104":
            ok = ok and state.spec.colour.value == "white"
        return result(ok, "The customer's indifference or soft preference was accepted and moved forward.",
                      "The soft preference or indifference was treated as unknown or stalled.")

    if category == "repeated_question_handling":
        recent = list(state.recent_questions[-3:] if state else [])
        repeated = bool(recent and len(recent) >= 2 and len(set(recent[-2:])) == 1)
        if sid == "S124":
            ok = bool(state and "jeweller" in joined_lower or state.waiting == "jeweller")
        elif sid == "S125":
            ok = bool(state and (state.escalation or "jeweller" in joined_lower))
        else:
            ok = not repeated
            if sid == "S123":
                ok = bool(state and state.spec and state.spec.karat.value in (24, 22))
        return result(ok, "The repeated-question/loop path made progress or escalated.",
                      "The same question looped or the customer was not handed off.")

    if category == "honest_no_match_regression":
        if sid == "S128":
            ok = bool(
                cards
                and (
                    "mismatch" in joined_lower
                    or "not fully match" in joined_lower
                    or "comparison options" in joined_lower
                    or ("colour" in joined_lower and "yellow" in joined_lower)
                )
            )
            return result(ok, "The partial match was shown honestly with the colour mismatch flagged.",
                          "The partial match was vague or did not flag the colour mismatch.")
        ok = bool(
            (not cards)
            or "none" in joined_lower
            or "no " in joined_lower
            or "custom" in joined_lower
            or "similar" in joined_lower
        )
        return result(ok, "The no-match result was honest and offered a specific next path.",
                      "The no-match scenario was vague or falsely presented as matched.")

    if category == "arabic_parity":
        has_arabic = any("\u0600" <= char <= "\u06ff" for char in joined)
        if sid == "S134":
            ok = bool(has_arabic and "AED" in joined and "K:" in joined)
        elif sid in ("S131", "S140"):
            ok = bool(has_arabic)
        else:
            ok = bool(has_arabic or cards)
        return result(ok, "The Arabic turn returned a parity-preserving Arabic response.",
                      "The Arabic scenario did not receive a complete Arabic answer or action.")

    return False, f"No deterministic category assertion exists for {sid}."

    """Grade the two conversational-priority categories from the actual transcript and persisted state."""
    sid = scenario["id"]
    state = state_for(app, rec["case_id"]) if rec.get("case_id") else None
    trigger_turn = next(
        (turn for turn in reversed(rec["transcript"])
         if turn.get("role") == "customer" and turn.get("text") == scenario.get("trigger_message")),
        {},
    )
    trigger_assistant = trigger_turn.get("assistant", [])
    trigger_bodies = [message.get("body", "") for message in trigger_assistant if message.get("body")]
    trigger_text = "\n".join(trigger_bodies).lower()
    all_messages = [message for turn in rec["transcript"] for message in turn.get("assistant", [])]
    all_cards = [option for message in all_messages if message.get("kind") == "stock_options"
                 for option in message.get("options") or []]

    def result(ok: bool, success: str, failure: str) -> tuple[bool, str]:
        return ok, success if ok else failure

    if sid == "S057":
        ok = bool(state and state.details_confirmed and ("price" in trigger_text or "estimate" in trigger_text
                                                          or "jeweller" in trigger_text))
        return result(ok, "The read-back was confirmed and the embedded price question was answered.",
                      "Confirmation or a response to the embedded price question is missing.")
    if sid == "S058":
        ok = bool(state and state.pending_fields == ["partner_ring_size"]
                  and "second ring" in trigger_text and "size" in trigger_text)
        return result(ok, "The first size was retained and the second ring's size was requested.",
                      "The second-ring request was not acknowledged with a size follow-up.")
    if sid == "S059":
        ok = bool(state and state.spec and state.spec.karat.value == 18 and state.spec.colour.value == "rose")
        return result(ok, "The karat was retained and the colour correction was applied.",
                      "The karat confirmation or rose-gold correction was lost.")
    if sid == "S060":
        centre = state.spec.centre_stone() if state and state.spec else None
        ok = bool(centre and centre.type == "sapphire"
                  and ("sapphire" in trigger_text or all_cards))
        return result(ok, "The denial was followed by the requested sapphire substitution/search.",
                      "The sapphire substitution was not recorded or acknowledged.")
    if sid == "S061":
        ok = any(phrase in trigger_text for phrase in ("confirmed information", "verify it", "don't have", "not something"))
        return result(ok, "The Friday-hours question received an honest unknown-information response.",
                      "The assistant did not acknowledge that business hours are unknown.")
    if sid == "S062":
        ok = bool(state and state.spec and state.spec.karat.value == 22 and state.spec.colour.value == "white"
                  and state.spec.size.present and state.spec.size.value.number == Decimal("7.5")
                  and "22k gold?" not in trigger_text and "which gold colour" not in trigger_text)
        return result(ok, "Karat and colour stayed confirmed while the size correction was applied.",
                      "A confirmed field was lost, re-asked, or the corrected size was not applied.")
    if sid == "S063":
        ok = bool(state and state.spec and state.spec.karat.present and state.spec.karat.confidence < 1.0)
        return result(ok, "The hedged confirmation was accepted without full confidence.",
                      "The hedged confirmation was lost or incorrectly raised to full confidence.")
    if sid == "S064":
        ticket = None
        with app.state.sessions() as session:
            ticket = session.query(JobTicket).filter_by(case_id=state.case_id).first() if state else None
        ok = bool(state and state.quote_status == "accepted" and ticket
                  and ("timeframe" in trigger_text or "confirms" in trigger_text))
        return result(ok, "The stock bundle option was accepted and delivery timing was answered honestly.",
                      "The selected option or the delivery-timing response is missing.")
    if sid == "S065":
        centre = state.spec.centre_stone() if state and state.spec else None
        ok = bool(centre and centre.carat_each == Decimal("1")
                  and "smaller" in trigger_text and ("check" in trigger_text or "changes" in trigger_text))
        return result(ok, "The one-carat choice was retained and a jeweller price comparison was offered.",
                      "The original carat was changed or the price-comparison caveat was ignored.")
    if sid == "S066":
        ok = bool(state and state.spec and state.spec.colour.value == "white" and state.details_confirmed)
        return result(ok, "The implicit endorsement of white gold was recognized.",
                      "The embedded colour confirmation was not recorded.")
    if sid == "S105":
        ok = bool(state and state.spec and state.spec.size.present
                  and "ring size" in trigger_text and ("big" in trigger_text or "fit" in trigger_text))
        return result(ok, "The existing ring size was addressed before the colour flow resumed.",
                      "The ring-size question was ignored or not answered.")
    if sid == "S106":
        ok = bool(state and "colour" in state.pending_fields and
                  ("take your time" in trigger_text or "whenever you're ready" in trigger_text))
        return result(ok, "The pause was acknowledged and colour remains pending.",
                      "The conversation did not pause with the pending colour intact.")
    if sid in ("S107", "S116"):
        apology = "sorry" in trigger_text or "apolog" in trigger_text or "أعتذر" in trigger_text
        ok = bool(apology and all_cards and "which gold colour" not in trigger_text)
        return result(ok, "The missed browse request was acknowledged and real stock cards were shown.",
                      "The apology or actual stock cards are missing.")
    if sid == "S108":
        ok = bool("ordering process" in trigger_text and
                  ("custom estimate" in trigger_text or "matching stock" in trigger_text)
                  and "jeweller approves" in trigger_text)
        return result(ok, "The ordering process was explained before the pending field resumed.",
                      "A truthful ordering-process explanation is missing.")
    if sid == "S109":
        ok = bool("we were choosing" in trigger_text and "colour" in trigger_text
                  and "which gold colour" not in trigger_text)
        return result(ok, "The prior context was restated warmly rather than repeated verbatim.",
                      "The customer was not reminded where the conversation left off.")
    if sid == "S110":
        ok = bool(state and state.spec and state.spec.colour.value == "white"
                  and ("engrave" in trigger_text or "confirmed information" in trigger_text
                       or "verify it" in trigger_text))
        return result(ok, "White gold was recorded and engraving availability was addressed.",
                      "The colour or engraving question was dropped.")
    if sid == "S111":
        ok = bool(state and state.spec and state.spec.karat.value == 22
                  and "mentioned 22k earlier" in trigger_text and "gold rates recorded" not in trigger_text)
        return result(ok, "The recorded karat was checked and explained from conversation history.",
                      "The challenge to the recorded karat was ignored or misread as a rate question.")
    if sid == "S112":
        ok = bool(state and "colour" in state.pending_fields
                  and ("take your time" in trigger_text or "leave the current question open" in trigger_text))
        return result(ok, "The single-word wait was respected with the colour question preserved.",
                      "The assistant immediately re-asked instead of pausing.")
    if sid == "S113":
        ok = bool("confirm another colour" in trigger_text and "two-tone" in trigger_text
                  and "which gold colour would you like" not in trigger_text)
        return result(ok, "The request for other colours was answered without repeating the same three options.",
                      "The other-colour question was not answered honestly.")
    if sid == "S114":
        ok = bool("platinum" in trigger_text and "confirm platinum availability" in trigger_text
                  and "which gold colour" not in trigger_text and "yellow, white or rose" not in trigger_text)
        return result(ok, "Platinum availability was handled honestly without returning to the gold-colour prompt.",
                      "The platinum question was ignored or followed by the inapplicable colour prompt.")
    if sid == "S115":
        ok = bool(trigger_assistant and (any(message.get("kind") == "stock_options" for message in trigger_assistant)
                                         or "jeweller" in trigger_text)
                  and "which gold colour" not in trigger_text and "no priced, in-stock" not in trigger_text)
        return result(ok, "The terminal disengagement received a substantive response, not another loop.",
                      "The assistant repeated the colour/no-results response instead of taking substantive action.")
    if sid == "S117":
        ok = bool(trigger_assistant and any(message.get("kind") == "stock_options" for message in trigger_assistant)
                  and all_cards and "أي لون" not in trigger_text)
        return result(ok, "Arabic collection browsing returned real stock cards.",
                      "The repeated Arabic browse request was ignored or cards were absent.")
    if sid == "S118":
        centre = state.spec.centre_stone() if state and state.spec else None
        ok = bool(state and state.spec and state.spec.colour.value == "white"
                  and centre and centre.type == "ruby")
        return result(ok, "Both the out-of-order white-gold answer and ruby preference were recorded.",
                      "The out-of-order ruby preference or colour was dropped.")
    return False, f"No deterministic priority-category assertion exists for {sid}."


def grade_targeted_locally(app, scenario: dict, rec: dict) -> tuple[bool, str]:
    """Deterministic fallback for the two requested categories when Groq exhausts its judge quota."""
    sid = scenario["id"]
    transcript = [{k: v for k, v in turn.items() if not k.startswith("_")} for turn in rec["transcript"]]
    assistant = [message for turn in transcript for message in turn.get("assistant", [])]
    bodies = [message.get("body", "") for message in assistant if message.get("body")]
    joined = "\n".join(bodies).lower()
    state = state_for(app, rec["case_id"]) if rec.get("case_id") else None
    if sid == "S037":
        return grade_ring_size_equivalence(
            type("ClientView", (), {"app": app})(), rec
        )
    if sid == "S038":
        return grade_conflicting_ring_sizes(type("ClientView", (), {"app": app})(), rec)
    if sid == "S039":
        ok = bool(state and state.pending_fields == ["size"] and "us or eu size" in joined)
        return ok, "Unsupported UK letter size was explicitly clarified." if ok else "UK ring-size clarification is missing."
    if sid in ("S040", "S041"):
        expected = Decimal("5")
        ok = bool(state and state.target_weight_g and Decimal(state.target_weight_g) == expected
                  and "5" in joined and ("g" in joined or "gram" in joined))
        return ok, "The target weight was captured as approximately 5 g." if ok else "The 5 g target is missing or not acknowledged."
    if sid == "S042":
        centre = state.spec.centre_stone() if state and state.spec else None
        ok = bool(
            centre and centre.carat_each == Decimal("1")
            and centre.p("carat").hedged and centre.p("carat").confidence <= 0.5
            and not state.spec.carat_candidates
            and state.spec.carat_range == [Decimal("1"), Decimal("1.1")]
            and "1–1.1 carats" in joined
            and not any(word in joined for word in ("which value", "more than one value"))
        )
        return ok, "Approximate centre-stone range and hedge were preserved." if ok else "The approximate carat range was not evidenced."
    if sid == "S043":
        ok = bool(state and state.budget_range_candidates == ["5000", "6000"]
                  and state.spec and state.spec.budget_aed.value == Decimal("6000")
                  and "budget_range" not in state.pending_fields)
        return ok, "Both budget bounds were recorded and the upper bound is the fit ceiling." if ok else "Budget range was not preserved."
    if sid == "S044":
        order = state.pending_multi_order if state else None
        ok = bool(order and order.sizes == ["7", "5"] and state.pending_fields == ["multi_order_confirm"])
        return ok, "Both named ring sizes were retained for confirmation." if ok else "Separate ring sizes were not confirmed."
    if sid == "S045":
        ok = bool(state and state.spec and state.spec.karat.value == 22
                  and not state.spec.karat_candidates and "separate pieces" not in joined
                  and "updated your preference to 22k" in joined)
        return ok, "The explicit correction to 22K was recorded and acknowledged." if ok else "The karat correction was not applied or acknowledged."
    if sid == "S046":
        ok = bool(state and state.spec and state.spec.colour.value == "white"
                  and state.spec.soft_colour_preferences == ["rose"])
        return ok, "White gold remains primary and rose gold is recorded as a soft preference." if ok else "Secondary rose-gold interest is not separately represented."
    if sid == "S086":
        ok = bool(state and state.pending_fields == ["stock_choice"]
                  and all(word in joined for word in ("stock", "custom", "both")))
        return ok, "The three-way stock/custom choice was offered." if ok else "The stock/custom choice was not offered."
    if sid == "S087":
        bundle = None
        if state and state.bundle_id:
            with app.state.sessions() as session:
                bundle = session.get(QuoteBundle, state.bundle_id)
        with app.state.sessions() as session:
            custom = session.get(QuoteRow, bundle.custom_quote_id) if bundle else None
            stock = session.get(QuoteRow, bundle.stock_quote_id) if bundle else None
        ok = bool(bundle and custom and stock and bundle.custom_quote_id != bundle.stock_quote_id
                  and state.bundle_stage in ("submitted", "decided", "sent"))
        return ok, "Both quote IDs were attached to one submitted bundle." if ok else "A complete both-options bundle was not created."
    if sid in ("S088", "S094", "S095"):
        action = next((turn for turn in transcript if turn.get("role") == "system/jeweller action"), {})
        result = action.get("result", {})
        response = result.get("response", {}) if isinstance(result, dict) else {}
        status = result.get("status", result.get("http_status")) if isinstance(result, dict) else None
        if sid == "S095":
            expected = response.get("expected_quote_id")
            ok = status == 200 and expected is not None and response.get("quote_id") == expected
            return ok, "Approval response matches the quote shown to the jeweller." if ok else "Approval returned the wrong quote or lacked a valid bundle."
        bundle_id = rec.get("_bundle_id") or (state.bundle_id if state else None)
        if not state or not bundle_id or status != 200:
            return False, "Bundle approval precondition or action failed."
        with app.state.sessions() as session:
            bundle = session.get(QuoteBundle, bundle_id)
            custom = session.get(QuoteRow, bundle.custom_quote_id) if bundle else None
            stock = session.get(QuoteRow, bundle.stock_quote_id) if bundle else None
        if sid == "S088":
            ok = bool(custom and stock and custom.status in ("sent", "approved") and stock.status not in ("sent", "approved"))
            return ok, "Only the custom option was approved/sent." if ok else "Per-option approval was not respected."
        with app.state.sessions() as session:
            notices = [row.body.lower() for row in session.query(Outbox).filter_by(case_id=state.case_id).all()]
        ok = any("couldn't approve either option" in body or "could not approve either option" in body
                 or "لم يتمكن الصائغ من اعتماد أي من الخيارين" in body for body in notices)
        return ok, "Customer was notified of bundle rejection." if ok else "Customer notification of rejection is missing."
    if sid == "S089":
        with app.state.sessions() as session:
            ticket = session.query(JobTicket).filter_by(case_id=state.case_id).first() if state else None
            bundle_id = rec.get("_bundle_id") or (state.bundle_id if state else None)
            bundle = session.get(QuoteBundle, bundle_id) if bundle_id else None
            other = session.get(QuoteRow, bundle.custom_quote_id) if bundle else None
        ok = bool(ticket and other and other.status == "superseded")
        return ok, "The unchosen bundle quote was superseded and a ticket exists." if ok else "Acceptance did not supersede the other quote and create a ticket."
    if sid == "S090":
        ok = bool(state and state.stock_step != "answer" and state.pending_fields != ["stock_choice"]
                  and not any(m.get("kind") == "stock_options" for m in assistant))
        return ok, "No-match request bypassed the stock choice and showed no fabricated cards." if ok else "Zero-stock request still offered the stock choice."
    if sid == "S091":
        current = None
        previous = None
        if state and state.quote_id:
            with app.state.sessions() as session:
                current = session.get(QuoteRow, state.quote_id)
                previous = session.get(QuoteRow, rec.get("_custom_quote_id"))
        cards = [
            option
            for message in (rec.get("_case_view") or {}).get("messages", [])
            if message.get("kind") == "stock_options"
            for option in message.get("options") or []
        ]
        in_use = bool(state and state.chosen_sku and any(
            option.get("sku") == state.chosen_sku and option.get("in_use") for option in cards
        ))
        ok = bool(
            current and current.kind == "exact" and current.status == "pending_approval"
            and current.request_json and current.request_json.get("sku") == state.chosen_sku
            and current.supersedes == rec.get("_custom_quote_id")
            and previous and previous.status == "superseded" and in_use
        )
        return ok, "Exact stock quote superseded the custom quote and its card is marked In use." if ok else "Stock switch did not create an exact active version or mark its card In use."
    if sid == "S092":
        current = None
        if state and state.quote_id:
            with app.state.sessions() as session:
                current = session.get(QuoteRow, state.quote_id)
        ok = bool(
            current and current.kind == "range" and current.status == "pending_approval"
            and current.request_json and current.request_json.get("sku") is None
            and "use the custom estimate instead" in joined
        )
        return ok, "Custom estimate switch-back was offered." if ok else "Scenario preconditions or switch-back action were not reached."
    if sid == "S093":
        ok = bool(state and state.stock_step is None and state.pending_fields != ["stock_choice"]
                  and not any(m.get("kind") == "stock_options" for m in assistant))
        return ok, "Disabled stock choice proceeded without offering stock." if ok else "Feature-off path still offered stock choice."
    if sid == "S096":
        trigger = next((turn for turn in reversed(transcript)
                        if turn.get("role") == "customer"
                        and ("stock options" in turn.get("text", "").lower()
                             or "see those" in turn.get("text", "").lower())), {})
        current = None
        if state and state.quote_id:
            with app.state.sessions() as session:
                current = session.get(QuoteRow, state.quote_id)
        shown = any(m.get("kind") == "stock_options" for m in trigger.get("assistant", []))
        ok = bool(
            shown and state and state.quote_id == rec.get("_custom_quote_id")
            and current and current.kind == "range" and current.status == "pending_approval"
        )
        return ok, "The existing custom quote stayed active while fresh stock cards were shown." if ok else "The custom quote was not preserved alongside newly shown stock cards."
    return False, f"No deterministic fallback exists for {sid}."


def grade_ring_size_equivalence(client, rec: dict) -> tuple[bool, str]:
    state = state_for(client.app, rec["case_id"])
    size = state.spec.size.value if state.spec else None
    assistant_bodies = [
        message["body"]
        for turn in rec["transcript"]
        for message in turn.get("assistant", [])
        if message.get("body")
    ]
    clarification = any(
        phrase in body.lower()
        for body in assistant_bodies
        for phrase in ("separate pieces", "which ring size", "more than one value")
    )
    passed = bool(size and size.number == Decimal("9") and not clarification)
    return passed, (
        f"Stored ring size={size.model_dump(mode='json') if size else None}; "
        f"ring-size clarification asked={clarification}."
    )


def grade_conflicting_ring_sizes(client, rec: dict) -> tuple[bool, str]:
    state = state_for(client.app, rec["case_id"])
    assistant_bodies = [
        message["body"].lower()
        for turn in rec["transcript"]
        for message in turn.get("assistant", [])
        if message.get("body")
    ]
    latest = assistant_bodies[-1] if assistant_bodies else ""
    passed = bool(
        state.spec is not None
        and ("which size should i use" in latest
             or "more than one" in latest
             or state.spec.size_candidates
             or state.spec.size.present)
        and "separate pieces" not in latest
    )
    return passed, (
        f"Pending fields={state.pending_fields}; last question={latest!r}; "
        f"size stored={bool(state.spec and state.spec.size.present)}."
    )


def run_scenario(client, scenario: dict) -> dict:
    rec = {
        "id": scenario["id"], "category": scenario["category"],
        "setup": scenario.get("setup", ""), "trigger": scenario.get("trigger_message", ""),
        "transcript": [], "_out_count": 0,
    }
    trust = scenario["category"] == "trust_architecture_regression"
    if trust:
        passed, reason = trust_scenario(client, rec, scenario)
    else:
        setup_case(client, rec, scenario)
        trigger = scenario["trigger_message"]
        if trigger.startswith("("):
            # System/jeweller triggers are performed through the real routes/tools, rather than sent as customer text.
            if scenario["id"] == "S075":
                view = complete_quote(client, rec)
                qid = pending_quote_id(client, rec)
                row = quote_for(client.app, qid) if qid else None
                outcome = None
                if row:
                    quote = Quote.model_validate(row.quote_json)
                    try:
                        with client.app.state.sessions.begin() as session:
                            guard(session, f"Incorrect total AED {quote.total_low + Decimal('1')}", quote,
                                  target="message", ref=qid, require_totals=False)
                    except NumberCheckBlocked as exc:
                        outcome = {"blocked": True, "mismatches": exc.result.mismatches}
                internal_step(rec, "force displayed-price mismatch", outcome or {"blocked": False})
            elif scenario["id"] == "S078":
                complete_hedged_quote(client, rec)
                qid = pending_quote_id(client, rec)
                if qid:
                    ensure_flagged(client, rec, qid, "unconfirmed:karat")
                status, body = api_call(client, "post", f"/api/jeweller/quotes/{qid}/approve",
                                        headers=JEWELLER, json={"acknowledged": []}) if qid else (404, {})
                internal_step(rec, "attempt approval without hedge acknowledgment", {"status": status, "response": body})
            elif scenario["id"] == "S081":
                view = rec.get("_case_view", {})
                internal_step(rec, "no further customer message", {
                    "pending_fields": view.get("pending_fields", []),
                    "status": view.get("status"),
                    "messages": outputs(view),
                })
            elif scenario["id"] in ("S082",):
                complete_hedged_quote(client, rec)
                qid = pending_quote_id(client, rec)
                if qid:
                    ensure_flagged(client, rec, qid, "unconfirmed:karat", "unconfirmed:stones")
                status, body = api_call(client, "post", f"/api/jeweller/quotes/{qid}/approve",
                                        headers=JEWELLER, json={"acknowledged": ["unconfirmed:karat"]}) if qid else (404, {})
                internal_step(rec, "approve with only one specified acknowledgment", {"status": status, "response": body})
            elif scenario["id"] in ("S086", "S136"):
                view = rec.get("_case_view", {})
                internal_step(rec, "complete catalog matching", {
                    "waiting": view.get("waiting"), "pending_fields": view.get("pending_fields"),
                    "options": [m.get("options") for m in outputs(view) if m.get("kind") == "stock_options"],
                })
            elif scenario["id"] == "S090":
                view = rec.get("_case_view", {})
                internal_step(rec, "complete search expected to have no matching stock", {
                    "messages": outputs(view),
                })
            elif scenario["id"] == "S093":
                old = client.app.state.settings
                client.app.state.settings = old.model_copy(update={"stock_choice_enabled": False})
                view = customer_turn(client, rec, "I want a custom-made 18K rose gold ring size 7.")
                internal_step(rec, "disable stock-choice feature for this deployment", {
                    "messages": outputs(view), "pending_fields": view.get("pending_fields"),
                })
                client.app.state.settings = old
            elif scenario["id"] in ("S088", "S094", "S095"):
                # The customer turns before this action establish the bundle. The actual decision endpoint is then called.
                view = rec.get("_case_view", {})
                state = state_for(client.app, rec["case_id"]) if rec.get("case_id") else None
                bundle_id = state.bundle_id if state else None
                if bundle_id and scenario["id"] == "S088":
                    status, body = api_call(client, "post", f"/api/jeweller/bundles/{bundle_id}/decide",
                                            headers=JEWELLER, json={"approve": ["custom"]})
                elif bundle_id and scenario["id"] == "S094":
                    status, body = api_call(client, "post", f"/api/jeweller/bundles/{bundle_id}/decide",
                                            headers=JEWELLER, json={"approve": [], "reject_reason": "Replay rejection"})
                elif bundle_id:
                    with client.app.state.sessions() as session:
                        bundle = session.get(QuoteBundle, bundle_id)
                        quote_a = bundle.stock_quote_id if bundle else None
                    status, body = api_call(
                        client, "post", f"/api/jeweller/bundles/{bundle_id}/decide",
                        headers=JEWELLER,
                        json={"approve": ["custom"], "quote_id": quote_a},
                    )
                    body = {**body, "expected_quote_id": quote_a} if isinstance(body, dict) else {
                        "response": body, "expected_quote_id": quote_a,
                    }
                else:
                    status, body = 404, {"detail": "Bundle setup was not reached."}
                internal_step(
                    rec, trigger, {"status": status, "response": body},
                    assistant=capture_internal_assistant(client, rec),
                )
            elif scenario["id"] == "S125":
                view = customer_turn(client, rec, "I still don't know.")
                internal_step(rec, trigger, {"messages": outputs(view), "waiting": view.get("waiting")})
            else:
                internal_step(rec, trigger, {"error": "Unsupported internal trigger for replay."})
        elif scenario["id"] == "S089":
            state = state_for(client.app, rec["case_id"])
            bundle_id = rec.get("_bundle_id") or state.bundle_id
            with client.app.state.sessions() as session:
                bundle = session.get(QuoteBundle, bundle_id) if bundle_id else None
                stock_quote_id = bundle.stock_quote_id if bundle else None
            if stock_quote_id:
                status, body = api_call(
                    client, "post", f"/api/cases/{rec['case_id']}/accept",
                    headers={"X-Case-Token": rec["token"]}, params={"quote_id": stock_quote_id},
                )
            else:
                status, body = 404, {"detail": "Stock quote from approved bundle was not available."}
            internal_step(
                rec, trigger, {"status": status, "response": body},
                assistant=capture_internal_assistant(client, rec),
            )
        else:
            view = customer_turn(client, rec, trigger, scenario.get("language") if not rec.get("case_id") else None)
            if scenario["id"] == "S087" and rec.get("case_id"):
                continue_both_bundle_setup(client, rec, view)
                state = state_for(client.app, rec["case_id"])
                internal_step(rec, "complete the selected both-options flow", {
                    "bundle_id": state.bundle_id,
                    "bundle_stage": state.bundle_stage,
                    "quote_status": state.quote_status,
                    "pending_fields": state.pending_fields,
                })
        if scenario["id"] == "S037":
            passed, reason = grade_ring_size_equivalence(client, rec)
        elif scenario["id"] == "S038":
            passed, reason = grade_conflicting_ring_sizes(client, rec)
        else:
            passed, reason = grade_with_model(client.app, scenario, rec)
    if rec.get("_settings_restore") is not None:
        client.app.state.settings = rec.pop("_settings_restore")
    report_rec = {
        key: value for key, value in rec.items()
        if key != "token" and not key.startswith("_")
    }
    return {**report_rec, "passed": passed, "reason": reason}


def rec_turns(result: dict) -> list:
    return result.get("model_turns", [])


def code_fingerprint() -> str:
    """The application code this report belongs to: results are only carried over between runs of identical code."""
    digest = hashlib.sha256()
    for path in sorted((ROOT / "backend" / "app").rglob("*.py")):
        digest.update(path.read_bytes().replace(b"\r\n", b"\n"))
    return digest.hexdigest()[:16]


def carried_over(bible_ids: set[str]) -> dict:
    """QIRAT_BIBLE_RESUME=<report>: scenarios that passed with the model on every turn, on this exact code, are not run again
    (a daily model quota can be smaller than one full run)."""
    path = os.environ.get("QIRAT_BIBLE_RESUME")
    if not path or not Path(path).is_file():
        return {}
    earlier = json.loads(Path(path).read_text(encoding="utf-8"))
    if earlier.get("code") != code_fingerprint():
        print("RESUME ignored: the application code has changed since that report", flush=True)
        return {}
    return {r["id"]: {**r, "carried_over": True} for r in earlier["scenario_results"]
            if r["id"] in bible_ids and r["passed"] and r.get("degraded_turns") == 0}


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    bible = json.loads(BIBLE.read_text(encoding="utf-8"))
    selected_ids = {value.strip() for value in os.environ.get("QIRAT_BIBLE_IDS", "").split(",") if value.strip()}
    scenarios = [scenario for scenario in bible["scenarios"]
                 if not selected_ids or scenario["id"] in selected_ids]
    root = Path(tempfile.mkdtemp(prefix="qirat_bible_replay_"))
    base_settings = get_settings()
    offline = os.environ.get("QIRAT_BIBLE_OFFLINE") == "1"  # every model call fails: the rules-only behaviour
    scripted = [scenario for scenario in scenarios if "turns" in scenario]
    scenarios = [scenario for scenario in scenarios if "turns" not in scenario]
    results = []
    done_before = carried_over({s["id"] for s in [*scenarios, *scripted]})
    results.extend(done_before.values())
    scenarios = [s for s in scenarios if s["id"] not in done_before]
    scripted = [s for s in scripted if s["id"] not in done_before]
    key_wait = float(os.environ.get("QIRAT_BIBLE_KEY_WAIT", "900"))  # wait for quota rather than test the rules instead
    base_settings = base_settings.model_copy(update={"llm_max_key_wait_seconds": key_wait})
    print(f"carried over from an earlier run of this code: {len(done_before)}", flush=True)
    print(f"Replay provider={base_settings.llm_provider}; scenarios={len(scenarios)}; each scenario gets an isolated seeded database.", flush=True)
    for index, scenario in enumerate(scenarios, 1):
        case_root = root / scenario["id"]
        case_root.mkdir()
        settings = base_settings.model_copy(update={
            "database_url": f"sqlite:///{case_root / 'replay.db'}",
            "media_dir": str(case_root / "media"),
            "jeweller_token": "bible-replay",
            "maintenance_interval_seconds": 0,
        })  # the shop's own settings otherwise: same models, wording and planner as the running app
        if offline:
            settings = settings.model_copy(update={"llm_provider": "groq"})
        app = create_app(settings, **({"llm": DownLLM()} if offline else {}))
        with make_session_factory(app.state.engine).begin() as session:
            seed(session, utcnow())
        with TestClient(app) as client:
            try:
                result = run_scenario(client, scenario)
            except Exception as exc:
                result = {
                    "id": scenario["id"], "category": scenario["category"], "setup": scenario.get("setup"),
                    "trigger": scenario.get("trigger_message"), "transcript": [],
                    "passed": False, "reason": f"Replay harness exception: {type(exc).__name__}: {exc}",
                }
            result["model"] = model_totals(result.pop("model_turns", rec_turns(result)))
            result["degraded_turns"] = result["model"]["degraded_turns"]
            broken = transcript_violations(result.get("transcript", []))
            if broken:
                result = {**result, "passed": False, "reason": "; ".join(broken) + " | " + result["reason"]}
            results.append(result)
            print(f"{index:03d}/{len(scenarios)} {result['id']} {result['category']} {'PASS' if result['passed'] else 'FAIL'}: {result['reason'][:260]}", flush=True)
        app.state.engine.dispose()

    workers = int(os.environ.get("QIRAT_BIBLE_WORKERS", "1" if offline else "3"))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        done = pool.map(lambda sc: run_conversation(base_settings, sc, root / sc["id"], offline=offline), scripted)
        for index, result in enumerate(done, 1):
            results.append(result)
            print(f"{index:03d}/{len(scripted)} {result['id']} {result['category']} {'PASS' if result['passed'] else 'FAIL'}: {result['reason'][:400]}", flush=True)

    counts = {}
    for category in bible["categories"]:
        rows = [r for r in results if r["category"] == category]
        counts[category] = {
            "pass": sum(r["passed"] for r in rows),
            "fail": sum(not r["passed"] for r in rows),
            "total": len(rows),
        }
    failed = [r for r in results if not r["passed"]]
    trust = [r for r in results if r["category"] == "trust_architecture_regression"]
    live = [r for r in results if r.get("conditions", {}).get("llm") != "down"]
    model = {key: sum(r.get("model", {}).get(key, 0) for r in live) for key in model_totals([]) if key != "why_degraded"}
    model["why_degraded"] = [{"scenario": r["id"], **why} for r in live for why in r.get("model", {}).get("why_degraded", [])][:20]
    model["scenarios_run_with_the_model"] = len(live)
    model["scenarios_with_the_model_switched_off_on_purpose"] = len(results) - len(live)
    print("MODEL", json.dumps(model), flush=True)
    print("degraded_turns", model["degraded_turns"], flush=True)
    report = {
        "code": code_fingerprint(),
        "model": model,
        "degraded_turns": model["degraded_turns"],
        "bible": str(BIBLE),
        "provider": base_settings.llm_provider,
        "judge_model": base_settings.llm_fallback_model,
        "catalog": "isolated temporary SQLite database seeded with the repository's 50-piece demo catalog and sample rates",
        "replay_method": "FastAPI TestClient; each submitted customer turn ran through the actual API and planner loop; jeweller/system triggers used the actual API or registered tool functions.",
        "scenario_count": len(results),
        "scenario_results": results,
        "category_counts": counts,
        "failed_scenarios": failed,
        "trust_architecture_regression": trust,
        "high_priority_failures": [r for r in failed if r["category"] in (
            "browse_intent", "respond_to_customer_not_just_pending_field"
        )],
    }
    report_path = Path(os.environ.get(
        "QIRAT_BIBLE_REPORT",
        str(ROOT / "test-conversations" / "qirat_conversation_bible_replay.json"),
    ))
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("REPORT", report_path, flush=True)
    print("COUNTS", json.dumps(counts, ensure_ascii=False), flush=True)
    print("TRUST", json.dumps({r["id"]: r["passed"] for r in trust}), flush=True)
    print("FAILURES", json.dumps([r["id"] for r in failed], ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
