from datetime import datetime
from decimal import Decimal as D

import pytest
from fastapi.testclient import TestClient

from app.api.main import create_app
from app.config import Settings
from app.db.base import make_session_factory
from app.seed import seed

NOW = datetime(2026, 11, 15, 12, 0)
JW = {"Authorization": "Bearer test-token", "X-Jeweller-Name": "Salim"}


@pytest.fixture
def client(tmp_path):
    settings = Settings(database_url=f"sqlite:///{tmp_path / 'api.db'}", media_dir=str(tmp_path / "media"),
                        jeweller_token="test-token", llm_provider="fake")
    app = create_app(settings, clock=lambda: NOW)
    with make_session_factory(app.state.engine).begin() as s:
        seed(s, NOW)
    with TestClient(app) as c:
        c.app = app
        yield c


def start(client, text="Like this ring, in 18K rose gold, under AED 6,000", **extra):
    r = client.post("/api/cases", data={"text": text, **extra})
    assert r.status_code == 200, r.text
    return r.json()


def answer(client, case, text):
    r = client.post(f"/api/cases/{case['case_id']}/reply", data={"text": text},
                    headers={"X-Case-Token": case["access_token"]})
    assert r.status_code == 200, r.text
    return r.json()


def pending_quote(client):
    q = client.get("/api/jeweller/queue", headers=JW).json()["pending"]
    assert len(q) == 1
    return q[0]["quote_id"]


def test_health(client):
    assert client.get("/api/health").json()["status"] == "ok"


def test_full_flow_over_http(client):
    case = start(client)
    assert case["waiting"] == "customer" and case["pending_fields"] == ["size"]
    assert [m["kind"] for m in case["messages"]] == ["message", "question"]
    case2 = answer(client, case, "14")
    assert case2["waiting"] == "jeweller"
    assert all(m["kind"] != "quote" for m in case2["messages"])  # nothing sent yet

    qid = pending_quote(client)
    d = client.get(f"/api/jeweller/quotes/{qid}", headers=JW).json()
    assert d["status"] == "pending_approval" and d["quote"]["lines"] and len(d["matches"]) == 3
    assert d["preview"]["status"] == "ok" and "Illustration" in d["preview"]["label"]
    assert d["preview"]["image_url"].startswith("/api/media/previews/")
    assert all(l["source_ids"] for l in d["quote"]["lines"])
    size_row = next(r for r in d["spec_rows"] if r["field"] == "size")
    assert size_row["confidence"] == 1.0 and not size_row["flagged"]

    ok = client.post(f"/api/jeweller/quotes/{qid}/approve", headers=JW).json()
    assert ok["status"] == "sent" and ok["approved_by"] == "Salim" and ok["job_ticket_id"] is None  # sent, not yet ordered
    final = client.get(f"/api/cases/{case['case_id']}", headers={"X-Case-Token": case["access_token"]}).json()
    assert final["finished"] and any(m["kind"] == "quote" for m in final["messages"])
    assert not any("reference is JT-" in m["body"] for m in final["messages"])  # "order confirmed" waits for the customer's Accept
    assert client.post(f"/api/cases/{case['case_id']}/accept", headers={"X-Case-Token": case["access_token"]}).status_code == 200
    assert client.get(f"/api/jeweller/quotes/{qid}", headers=JW).json()["job_ticket_id"]  # the workshop job opens on acceptance


def test_jeweller_endpoints_require_the_token(client):
    for method, url in [("get", "/api/jeweller/queue"), ("get", "/api/jeweller/quotes/Q-2026-0001"),
                        ("post", "/api/jeweller/quotes/Q-2026-0001/approve"), ("get", "/api/jeweller/rates"),
                        ("get", "/api/jeweller/cases/C-2026-0001/trace")]:
        assert getattr(client, method)(url).status_code == 401
        assert getattr(client, method)(url, headers={"Authorization": "Bearer wrong"}).status_code == 401


def test_customer_cannot_read_or_write_another_case_without_token(client):
    case = start(client)
    cid = case["case_id"]
    assert client.get(f"/api/cases/{cid}").status_code == 404
    assert client.get(f"/api/cases/{cid}", headers={"X-Case-Token": "nope"}).status_code == 404
    assert client.post(f"/api/cases/{cid}/reply", data={"text": "14"}).status_code == 404


def test_approve_twice_conflicts_and_reject_sends_nothing(client):
    case = start(client, "18K rose gold ring size 12")
    qid = pending_quote(client)
    r = client.post(f"/api/jeweller/quotes/{qid}/reject", json={"reason": "weight too low"}, headers=JW)
    assert r.status_code == 200 and r.json()["status"] == "rejected"
    assert client.post(f"/api/jeweller/quotes/{qid}/approve", headers=JW).status_code == 409
    msgs = client.get(f"/api/cases/{case['case_id']}", headers={"X-Case-Token": case["access_token"]}).json()["messages"]
    assert all(m["kind"] != "quote" for m in msgs)


def test_edit_reprices_creates_new_version_and_old_cannot_be_approved(client):
    start(client, "18K rose gold ring size 12")
    qid = pending_quote(client)
    before = client.get(f"/api/jeweller/quotes/{qid}", headers=JW).json()
    # switch to a custom piece with a confirmed weight and a jeweller-set making charge
    r = client.post(f"/api/jeweller/quotes/{qid}/edit", headers=JW,
                    json={"sku": "__custom__", "confirmed_weight_g": "5.0", "making_override_aed": "400"})
    assert r.status_code == 200
    new = r.json()
    assert new["version"] == before["version"] + 1 and new["status"] == "pending_approval"
    assert new["supersedes"] == qid and new["kind"] == "exact"
    lines = {l["code"]: l for l in new["quote"]["lines"]}
    # 5.0 g x 360 = 1800.00; making 400.00; subtotal 2200.00; VAT 110.00; total 2310.00
    assert D(lines["metal"]["low"]) == D("1800.00") and D(lines["making"]["low"]) == D("400.00")
    assert D(new["quote"]["total_low"]) == D("2310.00")
    assert lines["making"]["source_ids"] == ["jeweller_override"]
    assert client.post(f"/api/jeweller/quotes/{qid}/approve", headers=JW).status_code == 409  # superseded
    assert [v["status"] for v in new["versions"]] == ["superseded", "pending_approval"]
    out = client.post(f"/api/jeweller/quotes/{new['quote_id']}/approve", headers=JW).json()
    assert out["status"] == "sent"


def test_edit_spec_field_reprices_with_edit_provenance(client):
    start(client, "18K rose gold ring size 12")
    qid = pending_quote(client)
    new = client.post(f"/api/jeweller/quotes/{qid}/edit", headers=JW,
                      json={"karat": 22, "sku": "__custom__"}).json()
    k = next(r for r in new["spec_rows"] if r["field"] == "karat")
    assert k["value"] == "22K" and k["source"] == "jeweller_edit" and new["quote"]["karat"] == 22
    assert client.post(f"/api/jeweller/quotes/{new['quote_id']}/edit", headers=JW,
                       json={"karat": 17}).status_code == 409


def test_jeweller_rate_entry_is_append_only(client):
    before = client.get("/api/jeweller/rates", headers=JW).json()["rates"]
    r = client.post("/api/jeweller/rates", headers=JW, json={"karat": 18, "rate_aed_per_g": "365.00", "note": "noon"})
    assert r.status_code == 200
    after = client.get("/api/jeweller/rates", headers=JW).json()["rates"]
    assert next(x for x in after if x["karat"] == 18)["rate_aed_per_g"] == "365.00"
    assert {x["id"] for x in before} != {x["id"] for x in after}
    assert client.post("/api/jeweller/rates", headers=JW, json={"karat": 17, "rate_aed_per_g": "1"}).status_code == 422
    assert client.post("/api/jeweller/rates", headers=JW, json={"karat": 18, "rate_aed_per_g": "-1"}).status_code == 422


def test_photo_requires_consent_and_valid_type(client):
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 50
    r = client.post("/api/cases", data={"text": "like this"}, files={"image": ("a.png", png, "image/png")})
    assert r.status_code == 400 and "Consent" in r.json()["detail"]
    r = client.post("/api/cases", data={"text": "like this", "consent": "true"},
                    files={"image": ("a.txt", b"hi", "text/plain")})
    assert r.status_code == 415
    ok = client.post("/api/cases", data={"text": "18K rose gold ring", "consent": "true"},
                     files={"image": ("a.png", png, "image/png")})
    assert ok.status_code == 200


def test_uploads_are_not_public_but_the_jeweller_can_fetch_them(client, tmp_path):
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 50
    client.post("/api/cases", data={"text": "18K rose gold ring", "consent": "true"},
                files={"image": ("a.png", png, "image/png")})
    name = next((tmp_path / "media" / "uploads").iterdir()).name
    assert client.get(f"/api/media/uploads/{name}").status_code == 404
    assert client.get(f"/api/jeweller/uploads/{name}").status_code == 401
    assert client.get(f"/api/jeweller/uploads/{name}", headers=JW).status_code == 200


def test_media_path_traversal_is_blocked(client):
    assert client.get("/api/media/../../etc/passwd").status_code in (404, 422)
    assert client.get("/api/media/previews/../../app.db").status_code == 404


def test_empty_request_rejected(client):
    assert client.post("/api/cases", data={"text": " "}).status_code == 400


def test_trace_endpoint_lists_steps_for_jeweller_only(client):
    case = start(client)
    t = client.get(f"/api/jeweller/cases/{case['case_id']}/trace", headers=JW).json()
    assert [s["tool"] for s in t["steps"]][:3] == ["extract_spec", "ask_customer", "wait_customer"]
    assert client.get(f"/api/cases/{case['case_id']}/trace").status_code in (404, 405)


def sent_via_http(client, text="18K rose gold ring size 12"):
    case = start(client, text)
    qid = pending_quote(client)
    client.post(f"/api/jeweller/quotes/{qid}/approve", headers=JW)
    return case, qid


def test_pdf_is_attached_to_the_sent_quote_and_downloadable(client):
    case, _ = sent_via_http(client)
    msgs = client.get(f"/api/cases/{case['case_id']}", headers={"X-Case-Token": case["access_token"]}).json()["messages"]
    quote_message = next(m for m in msgs if m["kind"] == "quote")
    url = quote_message["pdf_url"]
    assert url.startswith("/api/media/quotes/")
    r = client.get(url)
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    preview = quote_message["quote"]["preview"]
    assert preview["status"] == "ok" and "front, side and top" in preview["label"].lower()
    image = client.get(preview["image_url"])
    assert image.status_code == 200 and image.content.startswith(b"\x89PNG\r\n\x1a\n")


def test_rate_entry_reprices_and_drafts_an_update_that_needs_approval(client):
    case, qid = sent_via_http(client)
    hdr = {"X-Case-Token": case["access_token"]}
    r = client.post("/api/jeweller/rates", headers=JW, json={"karat": 18, "rate_aed_per_g": "390.00"}).json()
    assert len(r["repriced"]) == 1
    new_id = r["repriced"][0]["new_quote_id"]
    msgs = client.get(f"/api/cases/{case['case_id']}", headers=hdr).json()["messages"]
    assert all(m["kind"] != "reprice" for m in msgs)  # still a draft
    detail = client.get(f"/api/jeweller/quotes/{new_id}", headers=JW).json()
    assert detail["status"] == "pending_approval" and any(f.startswith("repriced") for f in detail["flags"])
    assert client.get(f"/api/jeweller/quotes/{qid}", headers=JW).json()["status"] == "superseded"
    client.post(f"/api/jeweller/quotes/{new_id}/approve", headers=JW)
    msgs = client.get(f"/api/cases/{case['case_id']}", headers=hdr).json()["messages"]
    assert any(m["kind"] == "reprice" for m in msgs)


def test_customer_accept_stops_repricing(client):
    case, _ = sent_via_http(client)
    hdr = {"X-Case-Token": case["access_token"]}
    assert client.post(f"/api/cases/{case['case_id']}/accept").status_code == 404  # needs the case token
    assert client.post(f"/api/cases/{case['case_id']}/accept", headers=hdr).status_code == 200
    assert client.post(f"/api/cases/{case['case_id']}/accept", headers=hdr).status_code == 409
    r = client.post("/api/jeweller/rates", headers=JW, json={"karat": 18, "rate_aed_per_g": "500.00"}).json()
    assert r["repriced"] == []


def test_maintenance_endpoint_and_reminder_flow(client):
    case, qid = sent_via_http(client)
    out = client.post("/api/jeweller/maintenance/run", headers=JW).json()
    assert out["repriced"] == [] and out["reminders_due"] == []
    assert client.post("/api/jeweller/maintenance/run").status_code == 401
    # make the reminder due by moving the app clock past it
    client.app.state.clock = lambda: datetime(2026, 11, 20, 12, 0)
    due = client.post("/api/jeweller/maintenance/run", headers=JW).json()["reminders_due"]
    assert len(due) == 1
    q = client.get("/api/jeweller/queue", headers=JW).json()
    assert len(q["reminders"]) == 1 and qid in q["reminders"][0]["draft"]
    rid = q["reminders"][0]["reminder_id"]
    assert client.post(f"/api/jeweller/reminders/{rid}/send", headers=JW).status_code == 200
    assert client.post(f"/api/jeweller/reminders/{rid}/send", headers=JW).status_code == 409
    msgs = client.get(f"/api/cases/{case['case_id']}", headers={"X-Case-Token": case["access_token"]}).json()["messages"]
    assert any(m["kind"] == "reminder" for m in msgs)


def test_trace_steps_have_summary_confidence_and_inputs_outputs(client):
    case, qid = sent_via_http(client)
    steps = client.get(f"/api/jeweller/cases/{case['case_id']}/trace", headers=JW).json()["steps"]
    tools = [s["tool"] for s in steps]
    assert tools[0] == "extract_spec" and "price_quote" in tools and "send_quote" in tools and tools[-1] == "finish"
    by = {s["tool"]: s for s in steps}
    assert by["price_quote"]["summary"].startswith(qid) and "AED" in by["price_quote"]["summary"]
    assert by["match_inventory"]["summary"].startswith("best SKU-")
    assert by["extract_spec"]["confidence"] is not None and by["extract_spec"]["input"]["text"]
    assert by["send_quote"]["output"]["status"] == "sent" and by["send_quote"]["summary"] == "sent"
    assert all(s["decided_by"] in ("policy", "llm", "fallback") and s["latency_ms"] is not None for s in steps)


def test_photo_can_be_sent_in_a_reply_with_consent_and_the_jeweller_can_view_it(client):
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 50
    case = start(client, "18K rose gold ring")
    hdr = {"X-Case-Token": case["access_token"]}
    r = client.post(f"/api/cases/{case['case_id']}/reply", data={"text": "like this"}, headers=hdr,
                    files={"image": ("a.png", png, "image/png")})
    assert r.status_code == 400 and "Consent" in r.json()["detail"]
    r = client.post(f"/api/cases/{case['case_id']}/reply", data={"text": "size 12", "consent": "true"}, headers=hdr,
                    files={"image": ("a.png", png, "image/png")})
    assert r.status_code == 200
    r = client.post(f"/api/cases/{case['case_id']}/reply", data={"text": "no budget in mind"}, headers=hdr)  # the one optional question
    assert r.status_code == 200
    qid = pending_quote(client)
    ref = client.get(f"/api/jeweller/quotes/{qid}", headers=JW).json()["spec"]["reference_images"]
    assert len(ref) == 1
    name = ref[0].replace("\\", "/").split("/")[-1]
    assert client.get(f"/api/jeweller/uploads/{name}", headers=JW).status_code == 200


def test_sent_quote_reaches_the_chat_as_a_structured_card_and_the_queue_describes_requests(client):
    case = start(client, "18K rose gold ring size 12 with a 0.5 carat diamond")
    q = client.get("/api/jeweller/queue", headers=JW).json()["pending"][0]
    assert q["summary"] == "18K rose gold ring" and q["request"].startswith("18K rose gold ring") and not q["has_photo"]
    client.post(f"/api/jeweller/quotes/{q['quote_id']}/approve", headers=JW)
    msgs = client.get(f"/api/cases/{case['case_id']}", headers={"X-Case-Token": case["access_token"]}).json()["messages"]
    card = next(m["quote"] for m in msgs if m["kind"] == "quote")
    assert card["ref"] == q["quote_id"] and card["kind"] == "exact" and card["total_low"] == "7164.94"
    assert all(m["quote"] is None for m in msgs if m["kind"] != "quote")
