"""Fill a running demo with a believable day of business, so the dashboard is not empty when you open it for an audience.

    1. python -m app.seed                       (a fresh database; stop the backend first, delete backend/var/dev.db)
    2. start the backend, then:  python backend/scripts/demo_data.py

It talks to the running API like a customer and a jeweller would (nothing is written to the database directly):

    * a stock piece accepted by the customer -> an order in the workshop
    * a custom quote approved, sent and accepted -> a new order
    * a quote the jeweller rejected (over the budget) -> History
    * one quote waiting for approval, over the customer's budget (so the fit panel has something to show)
    * one customer who asked for a person -> Needs attention
"""
from __future__ import annotations

import json
import sys
import urllib.parse
import urllib.request

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
JW = {"Authorization": "Bearer dev-token", "X-Jeweller-Name": "Jeweller", "Content-Type": "application/json"}


def call(path, data=None, headers=None, method=None, js=None):
    body = json.dumps(js).encode() if js is not None else (urllib.parse.urlencode(data).encode() if data is not None else None)
    req = urllib.request.Request(BASE + path, data=body, headers=headers or {}, method=method)
    with urllib.request.urlopen(req, timeout=90) as r:
        return json.load(r)


class Customer:
    def __init__(self, first):
        self.v = call("/api/cases", {"text": first})
        self.tok = {"X-Case-Token": self.v["access_token"]}

    def say(self, text):
        self.v = call(f"/api/cases/{self.v['case_id']}/reply", {"text": text}, self.tok)
        return self.v

    def until_quote(self, answers):
        for a in answers:
            if self.v["waiting"] != "customer":
                break
            self.say(a)
        return self.v

    def accept(self, quote_id=None):
        q = f"?quote_id={quote_id}" if quote_id else ""
        return call(f"/api/cases/{self.v['case_id']}/accept{q}", data={}, headers=self.tok, method="POST")


def pending():
    return call("/api/jeweller/queue", headers=JW)["pending"]


def approve(quote_id):
    try:
        return call(f"/api/jeweller/quotes/{quote_id}/approve", headers=JW, method="POST", js={"acknowledged": []})
    except urllib.error.HTTPError as e:  # price-driving details the customer never confirmed must be acknowledged by name
        detail = json.load(e)["detail"]
        need = [w.strip() for w in detail.split(":", 1)[1].split(".")[0].split(",")]
        return call(f"/api/jeweller/quotes/{quote_id}/approve", headers=JW, method="POST", js={"acknowledged": need})


def latest_pending_id(case_id=None):
    q = [x for x in pending() if case_id is None or x.get("case_id") == case_id]
    return q[0]["quote_id"] if q else None


def main():
    # 1. a stock piece, accepted, now in the workshop
    c = Customer("I'd like a rose gold solitaire ring with a 0.5 carat diamond, 18K, size 7")
    c.until_quote(["Stock options"])
    pick = next((m for m in c.v["messages"] if m.get("options")), None)
    if pick:
        c.say(pick["options"][0]["name"])
        q = latest_pending_id(c.v["case_id"])
        if q:
            approve(q)
            c.accept()
            order = call("/api/jeweller/orders", headers=JW)["items"][0]
            call(f"/api/jeweller/orders/{order['id']}/status", headers=JW, method="PUT", js={"status": "in_progress"})
    print("1 stock order done")

    # 2. a custom piece, approved, sent and accepted
    c = Customer("22K yellow gold bangle with a small emerald 0.3 carat")
    c.until_quote(["I don't know my size, I will decide later", "No fixed budget", "Custom quote", "Yes, that's right"])
    q = latest_pending_id(c.v["case_id"])
    if q:
        approve(q)
        c.accept()
    print("2 custom order done")

    # 3. a quote the jeweller turns down: far over the customer's budget
    c = Customer("18K white gold ring size 8 with a 1 carat diamond, budget AED 3000")
    c.until_quote(["Custom quote", "Yes, that's right"])
    q = latest_pending_id(c.v["case_id"])
    if q:
        call(f"/api/jeweller/quotes/{q}/reject", headers=JW, method="POST", js={"reason": "Well over the budget; offered a smaller stone by phone."})
    print("3 rejected quote done")

    # 4. waiting for approval, slightly over budget
    c = Customer("a 24K rose gold ring size 7 with a 4 carat pink sapphire, budget AED 8000")
    c.until_quote(["Custom quote", "Yes, and my budget is flexible"])
    print("4 pending quote done")

    # 5. someone who wants a person
    c = Customer("hello, can I talk to the jeweller about a wedding set?")
    print("5 needs-attention case done:", c.v["waiting"])


if __name__ == "__main__":
    main()
