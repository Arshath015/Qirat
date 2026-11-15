"""The acknowledgement gate lives in the API, not the button: a request that skips it is refused whatever the UI does."""
import pytest

from app.approval.service import ACK_FLAGS
from app.db.base import make_session_factory
from app.db.models import JobTicket, Outbox, QuoteRow
from tests.test_api import JW, client, pending_quote, start  # noqa: F401  (client is a fixture)


def pending_with_flags(client, flags):
    start(client, "18K rose gold ring size 12")
    qid = pending_quote(client)
    with make_session_factory(client.app.state.engine).begin() as s:
        row = s.get(QuoteRow, qid)
        row.flags_json = [*(row.flags_json or []), *flags]
    return qid


def untouched(client, qid):
    """A refused approval changed nothing: still pending, nobody approved it, nothing sent, no job ticket."""
    with make_session_factory(client.app.state.engine).begin() as s:
        row = s.get(QuoteRow, qid)
        assert row.status == "pending_approval" and row.approved_by is None and row.approved_at is None
        assert not any(f.startswith("acknowledged:") for f in row.flags_json or [])
        assert s.query(Outbox).filter_by(kind="quote").count() == 0
        assert s.query(JobTicket).count() == 0


def approve(client, qid, **kw):
    return client.post(f"/api/jeweller/quotes/{qid}/approve", headers=JW, **kw)


@pytest.mark.parametrize("flag", ACK_FLAGS)
def test_an_unacknowledged_flag_is_refused_by_the_api(client, flag):
    qid = pending_with_flags(client, [flag])
    for kw in ({}, {"json": {}}, {"json": {"acknowledged": []}}, {"json": {"acknowledged": ["photo:low_quality"]}},
               {"json": {"acknowledged": ["acknowledged:" + flag]}}, {"json": {"acknowledged": [flag.upper()]}},
               {"json": {"acknowledged": ["*"]}}):
        r = approve(client, qid, **kw)
        assert r.status_code == 409 and flag in r.json()["detail"], (kw, r.status_code, r.text)
        untouched(client, qid)
    assert approve(client, qid, json={"acknowledged": "all"}).status_code == 422  # a malformed body is not an acknowledgement
    untouched(client, qid)
    detail = client.get(f"/api/jeweller/quotes/{qid}", headers=JW).json()
    assert detail["ack_required"] == [flag]  # the screen is told exactly what to ask for


@pytest.mark.parametrize("flag", ACK_FLAGS)
def test_naming_the_flag_lets_the_approval_through_and_records_it(client, flag):
    qid = pending_with_flags(client, [flag])
    r = approve(client, qid, json={"acknowledged": [flag]})
    assert r.status_code == 200
    with make_session_factory(client.app.state.engine).begin() as s:
        row = s.get(QuoteRow, qid)
        assert row.status in ("approved", "sent") and f"acknowledged:{flag}" in row.flags_json and row.approved_by == "Salim"


def test_each_flag_must_be_named_not_just_some_of_them(client):
    qid = pending_with_flags(client, ["unconfirmed:karat", "unconfirmed:size"])
    r = approve(client, qid, json={"acknowledged": ["unconfirmed:karat"]})
    assert r.status_code == 409 and "unconfirmed:size" in r.json()["detail"] and "unconfirmed:karat" not in r.json()["detail"]
    untouched(client, qid)
    assert approve(client, qid, json={"acknowledged": ["unconfirmed:karat", "unconfirmed:size"]}).status_code == 200


def test_a_quote_without_such_flags_is_approved_with_no_acknowledgement(client):
    qid = pending_with_flags(client, ["photo:low_quality"])  # a flag that does not need acknowledging
    assert approve(client, qid).status_code == 200


def test_reject_does_not_need_an_acknowledgement(client):
    qid = pending_with_flags(client, ["unconfirmed:karat"])
    r = client.post(f"/api/jeweller/quotes/{qid}/reject", headers=JW, json={"reason": "check with the customer"})
    assert r.status_code == 200
