"""Orders: accepting a quote opens a workshop order, tells the customer, reserves a stock piece; the jeweller moves it along."""
from tests.test_stock_choice_api import begin, client, options_message, say  # noqa: F401  (client is a fixture)

JW = {"Authorization": "Bearer test-token", "X-Jeweller-Name": "Jeweller"}


def outs(v):
    return [m["body"] for m in v["messages"] if m["direction"] == "out"]


def accept_stock_piece(client):
    v = say(client, begin(client, "18K rose gold ring size 12"), "Show me the stock options")
    pick = options_message(v)["options"][0]
    sku = pick["sku"]
    v = say(client, say(client, v, pick["name"]), "yes")  # the chosen piece is read back first
    q = client.get("/api/jeweller/queue", headers=JW).json()["pending"][0]["quote_id"]
    assert client.post(f"/api/jeweller/quotes/{q}/approve", headers=JW, json={"acknowledged": ["photo_side_stones_unpriced"]}).status_code in (200, 409)
    client.post(f"/api/jeweller/quotes/{q}/approve", headers=JW, json={"acknowledged": []})
    r = client.post(f"/api/cases/{v['case_id']}/accept", headers={"X-Case-Token": v["access_token"]})
    assert r.status_code == 200, r.text
    return v, sku


def test_accepting_opens_an_order_confirms_to_the_customer_and_reserves_the_piece(client):
    v, sku = accept_stock_piece(client)
    view = client.get(f"/api/cases/{v['case_id']}", headers={"X-Case-Token": v["access_token"]}).json()
    assert any("Your reference is JT-" in b and "order is confirmed" in b for b in outs(view)), outs(view)[-3:]
    orders = client.get("/api/jeweller/orders", headers=JW).json()
    assert orders["counts"]["open"] == 1 and orders["items"][0]["sku"] == sku and orders["items"][0]["kind"] == "stock"
    assert orders["items"][0]["piece"] and orders["items"][0]["request"].startswith("18K rose gold ring")
    stock = {i["sku"]: i for i in client.get("/api/jeweller/stock", headers=JW).json()["items"]}
    assert stock[sku]["qty"] == 0  # reserved: shown as sold out and no longer offered


def test_the_jeweller_moves_an_order_along_and_the_customer_hears_when_it_is_ready(client):
    v, _ = accept_stock_piece(client)
    oid = client.get("/api/jeweller/orders", headers=JW).json()["items"][0]["id"]
    r = client.put(f"/api/jeweller/orders/{oid}/status", headers=JW, json={"status": "in_progress"})
    assert r.status_code == 200 and r.json()["status"] == "in_progress" and r.json()["status_label"] == "In the workshop"
    client.put(f"/api/jeweller/orders/{oid}/status", headers=JW, json={"status": "ready"})
    view = client.get(f"/api/cases/{v['case_id']}", headers={"X-Case-Token": v["access_token"]}).json()
    assert any("your piece is ready" in b for b in outs(view))
    assert client.put(f"/api/jeweller/orders/{oid}/status", headers=JW, json={"status": "nonsense"}).status_code == 422
    assert client.put("/api/jeweller/orders/JT-9999/status", headers=JW, json={"status": "ready"}).status_code == 404
    assert client.get("/api/jeweller/orders").status_code == 401


def test_a_reserved_piece_is_not_offered_to_the_next_customer(client):
    _, sku = accept_stock_piece(client)
    v2 = say(client, begin(client, "18K rose gold ring size 12"), "Show me the stock options")
    assert sku not in [o["sku"] for o in options_message(v2)["options"]]
