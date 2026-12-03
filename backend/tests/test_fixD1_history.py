"""The jeweller console's History: every quote that has left the approval queue, with date and status."""
from datetime import datetime, timedelta

from app.db.base import make_session_factory
from app.db.models import QuoteRow
from tests.test_api import JW, client, pending_quote, start  # noqa: F401  (client is a fixture)

BASE = datetime(2026, 11, 15, 9, 0)


def seed_history(client):
    """One pending quote and one of each decided status, with known dates."""
    start(client, "18K rose gold ring size 12")
    pending = pending_quote(client)
    with make_session_factory(client.app.state.engine).begin() as s:
        template = s.get(QuoteRow, pending)
        for i, status in enumerate(("approved", "sent", "accepted", "rejected", "superseded", "draft")):
            s.add(QuoteRow(id=f"Q-2026-90{i}", case_id=template.case_id, version=1, kind=template.kind, status=status,
                           quote_json=template.quote_json, spec_json=template.spec_json, flags_json=[],
                           approved_by=None if status in ("superseded", "draft") else "Salim",
                           approved_at=None if status in ("superseded", "draft") else BASE + timedelta(hours=i),
                           rejected_reason="too low" if status == "rejected" else None, created_at=BASE - timedelta(days=1, hours=-i)))
    return pending


def test_history_lists_decided_quotes_newest_first_with_date_and_status_but_not_pending_or_drafts(client):
    pending = seed_history(client)
    r = client.get("/api/jeweller/history", headers=JW)
    assert r.status_code == 200
    d = r.json()
    ids = [i["quote_id"] for i in d["items"]]
    assert pending not in ids and "Q-2026-905" not in ids  # not the pending approval, not a draft
    assert {i["status"] for i in d["items"]} == {"approved", "sent", "accepted", "rejected", "superseded"}
    assert ids[:4] == ["Q-2026-903", "Q-2026-902", "Q-2026-901", "Q-2026-900"]  # by decision date, newest first
    first = d["items"][0]
    assert first["status"] == "rejected" and first["rejected_reason"] == "too low" and first["decided_by"] == "Salim"
    assert first["date"] == (BASE + timedelta(hours=3)).isoformat() and first["total_low"] and first["summary"]
    sup = next(i for i in d["items"] if i["status"] == "superseded")
    assert sup["date"] == sup["created_at"] and sup["decided_by"] is None  # never decided: dated by when it was made
    assert d["counts"] == {"approved": 1, "sent": 1, "accepted": 1, "rejected": 1,
                           "customer_declined": 0, "superseded": 1}


def test_history_can_be_filtered_by_status_and_rejects_unknown_ones(client):
    seed_history(client)
    rows = client.get("/api/jeweller/history?status=sent", headers=JW).json()["items"]
    assert [i["quote_id"] for i in rows] == ["Q-2026-901"]
    assert client.get("/api/jeweller/history?status=pending_approval", headers=JW).status_code == 422
    assert client.get("/api/jeweller/history?status=bogus", headers=JW).status_code == 422


def test_history_needs_the_jeweller_token(client):
    assert client.get("/api/jeweller/history").status_code in (401, 403)


def test_a_real_approval_shows_up_in_history(client):
    start(client, "18K rose gold ring size 12")
    qid = pending_quote(client)
    assert client.post(f"/api/jeweller/quotes/{qid}/approve", headers=JW).status_code == 200
    items = client.get("/api/jeweller/history", headers=JW).json()["items"]
    assert [i["quote_id"] for i in items] == [qid] and items[0]["status"] in ("approved", "sent") and items[0]["decided_by"] == "Salim"
