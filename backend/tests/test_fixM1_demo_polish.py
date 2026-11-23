"""Things found by clicking through the demo in a browser."""
import cv2
import numpy as np

from app.messages.quick import quick_replies
from app.spec import rules
from tests.test_stock_choice_api import begin, client, say  # noqa: F401  (client is a fixture)


def outs(v):
    return [m["body"] for m in v["messages"] if m["direction"] == "out"]


def ring_png():
    img = np.full((420, 420, 3), 255, np.uint8)
    cv2.ellipse(img, (210, 250), (118, 118), 0, 0, 360, (115, 130, 205), 34)
    for x in (120, 165, 210, 255, 300):
        cv2.circle(img, (x, 118), 13, (235, 225, 220), -1)
        cv2.circle(img, (x, 118), 13, (150, 140, 130), 2)
    ok, buf = cv2.imencode(".png", img)
    return buf.tobytes()


def test_the_first_reply_to_a_photo_says_what_was_seen(client):
    r = client.post("/api/cases", data={"text": "can you make something like this in 18K rose gold, size 7?", "consent": "true"},
                    files={"image": ("r.png", ring_png(), "image/png")})
    assert r.status_code == 200, r.text
    seen = [b for b in outs(r.json()) if b.startswith("Thanks for the photo. I can see")]
    assert seen and "rose-gold metal" in seen[0] and "small stones" in seen[0], outs(r.json())


def test_the_budget_question_offers_ranges_and_no_fixed_budget():
    labels = [c["label"] for c in quick_replies(["budget_aed"], None, "en")]
    assert labels == ["Under AED 3,000", "AED 3,000 to 6,000", "AED 6,000 to 10,000", "No fixed budget"]
    for c in quick_replies(["budget_aed"], None, "en")[:3]:
        assert rules.extract_budget(rules.prepare(c["value"])) is not None, c


def test_confirming_the_stone_offers_the_stones_not_yes_or_no():
    labels = [c["label"] for c in quick_replies(["stone_type"], None, "en", confirming=["stone_type"])]
    assert "Diamond" in labels and "Yes" not in labels


def test_the_read_back_says_an_18k_ring():
    from app.spec.schema import Attr, Spec
    from app.tools.stock import _summary
    sp = Spec()
    sp.piece_type = Attr(value="ring", confidence=1.0)
    sp.karat = Attr(value=18, confidence=1.0)
    sp.colour = Attr(value="rose", confidence=1.0)
    assert _summary(sp, "en").startswith("an 18K rose gold ring")
    sp.karat = Attr(value=22, confidence=1.0)
    assert _summary(sp, "en").startswith("a 22K rose gold ring")
