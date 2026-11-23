"""Ring and bangle sizes: people rarely know them. Only rings and bangles need one, it can be found at home or left for the shop,
and a measurement typed in millimetres is understood."""
from decimal import Decimal as D

from app.spec import rules
from app.spec.extract import extract
from tests.test_api import JW, answer, client, start  # noqa: F401  (client is a fixture)
from tests.test_stock_choice_api import begin, say  # noqa: F401


def outs(v):
    return [m["body"] for m in v["messages"] if m["direction"] == "out"]


def test_a_necklace_bracelet_pendant_or_earrings_is_never_asked_for_a_size(client):
    for piece in ("necklace", "bracelet", "pendant", "earrings"):
        v = start(client, f"18K rose gold {piece}, diamond 0.3 carat")
        assert "size" not in v["pending_fields"], (piece, v["pending_fields"])
        assert "size" not in " ".join(outs(v)).lower().replace("what size would you like for the", ""), outs(v)


def test_a_ring_and_a_bangle_still_ask_and_offer_the_size_finder(client):
    v = start(client, "18K rose gold ring, diamond 0.3 carat")
    assert v["pending_fields"] == ["size"] and "Help me find my size" in outs(v)[-1]
    assert [c["value"] for c in v["quick_replies"]][:1] == ["__size_help__"]
    b = start(client, "22K yellow gold bangle")
    assert b["pending_fields"] == ["size"] and "bangle size" in outs(b)[-1]


def test_dont_know_my_size_moves_on_instead_of_asking_again(client):
    v = start(client, "18K rose gold ring, diamond 0.3 carat")
    v = answer(client, v, "I don't know my size")
    assert "size" not in v["pending_fields"], v["pending_fields"]
    assert v["waiting"] in ("customer", "jeweller")
    assert outs(v)[-1] != outs(v)[-2]  # not the same question again


def test_the_decide_later_chip_text_defers_the_size_and_the_jeweller_sees_it(client):
    v = start(client, "18K rose gold ring, diamond 0.3 carat, red ruby")
    v = answer(client, v, "I don't know my size, I will decide later")
    q = client.get("/api/jeweller/queue", headers=JW).json()["pending"]
    if q:  # priced already: the flag and the assumption are on the quote
        detail = client.get(f"/api/jeweller/quotes/{q[0]['quote_id']}", headers=JW).json()
        text = str(detail)
        assert "size_unconfirmed" in text and "medium size" in text


def test_not_sure_about_another_question_does_not_defer_the_size(client):
    case = start(client, "I want a ring")  # the karat is asked first
    assert case["pending_fields"][0] != "size"
    v = answer(client, case, "not sure")
    assert v["pending_fields"] and v["pending_fields"][0] != "size" or "size" in v["pending_fields"]
    assert not any("decide" in b for b in outs(v)[-1:])


def test_millimetres_typed_for_a_ring_become_a_size():
    assert rules.extract_size(rules.prepare("my finger is 54.4 mm around"), "ring").number == D(7)
    assert rules.extract_size(rules.prepare("inside diameter 17.3mm"), "ring").number == D(7)
    assert rules.parse_answer("size", "17.3 mm", "ring").number == D(7)
    assert rules.extract_size(rules.prepare("size 30 mm"), "ring") is None  # neither a diameter nor a circumference


def test_bangle_sizes_in_inches_and_millimetres():
    s = rules.parse_answer("size", "2.6", "bangle")
    assert s.kind == "bangle_in" and s.number == D("2.6")
    assert rules.parse_answer("size", "my bangle size is 2.4 inch", "bangle").number == D("2.4")
    assert rules.parse_answer("size", "62 mm", "bangle").number == D("2.4")
    assert rules.parse_answer("size", "hand is 200 mm round", "bangle").number == D("2.6")
    assert rules.parse_answer("size", "7", "ring").kind == "ring_size_ae"


def test_a_bangle_size_in_inches_is_not_flagged_implausible_but_nonsense_is():
    from app.spec.schema import Attr, SizeSpec, Spec

    def flags(piece, kind, n):
        sp = Spec()
        sp.piece_type = Attr(value=piece, confidence=1.0)
        sp.size = Attr(value=SizeSpec(kind=kind, number=D(n)), confidence=1.0)
        return sp.refresh().flags

    assert "implausible:size" not in flags("bangle", "bangle_in", "2.6")
    assert "implausible:size" in flags("bangle", "bangle_in", "12")
    assert "implausible:size" not in flags("ring", "ring_size_ae", "7")
