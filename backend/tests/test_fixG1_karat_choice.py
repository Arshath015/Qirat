"""'18 or 21' is not a karat: the assistant offers exactly those two, once, instead of repeating the whole list (chat glitch)."""
from app.messages.quick import quick_replies
from app.spec import rules
from tests.test_api import answer, client, start  # noqa: F401  (client is a fixture)


def test_two_karats_are_not_an_answer_whether_written_bare_or_with_k():
    for text in ("18 or 21", "18K or 21K", "18k or 21", "18 / 21", "عيار 18 او 21"):
        assert rules.parse_answer("karat", text) is None, text
    assert rules.extract_karat(rules.prepare("I want 18K or 21K gold")) is None  # nothing is picked for the customer
    assert rules.extract_karat(rules.prepare("18K rose gold ring")) == 18
    assert rules.extract_karat_alternatives("18 or 21", bare=True) == [18, 21]
    assert rules.extract_karat_alternatives(rules.prepare("18K ring, size 14 or 15")) == []  # sizes that happen to be karat numbers are not karats


def test_the_quick_replies_offer_only_the_karats_the_customer_named():
    labels = lambda r: [x["label"] for x in r]  # noqa: E731
    assert labels(quick_replies(["karat"], None, "en", karat_candidates=[18, 21])) == ["Just one, 18K", "Just one, 21K", "Two separate pieces"]
    assert len(quick_replies(["karat"], None, "en")) == 6


def test_the_conversation_follows_up_with_the_two_karats_then_accepts_the_choice(client):
    case = start(client, "do you have a ring like this in rose gold under 8000?")
    assert "karat" in case["pending_fields"] or "karat" in str(case.get("message", "")).lower()
    r = answer(client, case, "18 or 21")
    last = r["messages"][-1]["body"]
    assert "18K or 21K" in last and "Which gold karat would you like: 24K" not in last, last
    assert [q["label"] for q in r["quick_replies"] if q["field"] == "karat"] == ["Just one, 18K", "Just one, 21K", "Two separate pieces"]
    r = answer(client, case, "21K")
    assert "karat" not in r["pending_fields"]
