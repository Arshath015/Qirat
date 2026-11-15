"""'Use this piece': switching a quote to a stock piece gives that piece's exact price, as a new version awaiting approval."""
from tests.test_api import JW, client, pending_quote, start  # noqa: F401  (client is a fixture)


def pending_detail(client):
    start(client, "18K rose gold ring size 12")
    qid = pending_quote(client)
    return qid, client.get(f"/api/jeweller/quotes/{qid}", headers=JW).json()


def edit(client, qid, body):
    return client.post(f"/api/jeweller/quotes/{qid}/edit", headers=JW, json=body)


def test_choosing_a_stock_piece_reprices_to_its_exact_price_as_a_new_version(client):
    qid, d = pending_detail(client)
    assert d["kind"] == "range" and d["chosen_sku"] is None  # the custom estimate
    for m in [m for m in d["matches"] if m["total"]][:3]:  # every priced card works, not only the first
        r = edit(client, qid, {"sku": m["sku"]})
        assert r.status_code == 200, r.text
        new = r.json()
        assert new["kind"] == "exact" and new["quote"]["total_low"] == new["quote"]["total_high"] == m["total"]  # the price on the card
        assert new["chosen_sku"] == m["sku"] and new["status"] == "pending_approval" and new["supersedes"] == qid
        assert client.get(f"/api/jeweller/quotes/{qid}", headers=JW).json()["status"] == "superseded"
        qid = new["quote_id"]  # the next switch starts from the new version


def test_going_back_to_the_custom_estimate(client):
    qid, d = pending_detail(client)
    first = next(m for m in d["matches"] if m["total"])
    on_stock = edit(client, qid, {"sku": first["sku"]}).json()
    back = edit(client, on_stock["quote_id"], {"sku": "__custom__"}).json()
    assert back["kind"] == "range" and back["chosen_sku"] is None and back["status"] == "pending_approval"


def test_an_unknown_piece_cannot_be_chosen_and_a_decided_quote_cannot_be_edited(client):
    qid, d = pending_detail(client)
    assert edit(client, qid, {"sku": "SKU-NOPE"}).status_code == 409
    assert client.get(f"/api/jeweller/quotes/{qid}", headers=JW).json()["status"] == "pending_approval"  # nothing was superseded
    assert client.post(f"/api/jeweller/quotes/{qid}/approve", headers=JW).status_code == 200
    assert edit(client, qid, {"sku": d["matches"][0]["sku"]}).status_code == 409
