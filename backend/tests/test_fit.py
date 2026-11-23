"""The jeweller sees, before approving, whether a quote matches what the customer asked for (especially a re-priced version)."""
from tests.test_api import JW, client, pending_quote, start  # noqa: F401  (client is a fixture)


def detail(client, qid):
    return client.get(f"/api/jeweller/quotes/{qid}", headers=JW).json()


def test_a_quote_inside_the_budget_and_matching_the_request_is_close(client):
    start(client, "18K rose gold ring size 12, under AED 9000")
    d = detail(client, pending_quote(client))
    f = d["fit"]
    assert f["budget"]["status"] == "within" and f["overall"] == "close", f
    karat = next(c for c in f["checks"] if c["field"] == "karat")
    assert karat["status"] == "match" and karat["wanted"] == "18K"


def test_a_quote_over_the_budget_says_by_how_much(client):
    start(client, "18K rose gold ring size 12, under AED 2000")
    f = detail(client, pending_quote(client))["fit"]
    b = f["budget"]
    assert b["status"] in ("over", "may_exceed") and b["budget"] == "2000"
    assert f["overall"] in ("away", "differs") and float(b["over_by"]) > 0 and b["over_pct"]


def test_a_repriced_version_is_checked_against_the_customers_first_call_not_against_itself(client):
    start(client, "18K rose gold ring size 12, under AED 2000")
    q1 = pending_quote(client)
    r = client.post(f"/api/jeweller/quotes/{q1}/edit", headers=JW, json={"karat": 22, "colour": "yellow"})
    assert r.status_code == 200, r.text
    q2 = pending_quote(client)
    f = detail(client, q2)["fit"]
    by = {c["field"]: c for c in f["checks"]}
    assert by["karat"]["status"] == "differs" and by["karat"]["wanted"] == "18K" and by["karat"]["got"] == "22K"
    assert by["colour"]["status"] == "differs"
    assert f["budget"]["budget"] == "2000" and f["overall"] in ("away", "differs")


def test_a_stock_piece_swap_compares_the_pieces_own_karat_colour_and_stone(client):
    start(client, "18K rose gold ring size 12, 0.5 carat diamond")
    q1 = pending_quote(client)
    r = client.post(f"/api/jeweller/quotes/{q1}/edit", headers=JW, json={"sku": "SKU-1021"})  # a plain white-gold band
    assert r.status_code == 200, r.text
    f = detail(client, pending_quote(client))["fit"]
    by = {c["field"]: c for c in f["checks"]}
    assert by["colour"]["status"] == "differs" and by["colour"]["got"] == "white"
    assert by["centre_stone"]["status"] == "differs" and by["centre_stone"]["got"] == "no stones"
