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
    # ONE reply: a short warm opening joined to the first question (no separate "I see the photo" message before it)
    from app.messages.greetings import GREETINGS
    bodies = outs(r.json())
    assert len(bodies) == 1 and any(bodies[0].startswith(g) for g in GREETINGS["en"]["photo"]), bodies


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


def test_no_budget_answers_the_read_back_instead_of_asking_what_to_change():
    from app.planner import confirm
    for t in ("no budget", "I don't have a budget", "no fixed budget"):
        assert confirm.read_reply(t) == "yes", t
    assert confirm.read_reply("no") == "change" and confirm.read_reply("I want to change something") == "change"


def test_the_read_back_offers_budget_chips_only_when_there_is_a_budget():
    with_b = [c["label"] for c in quick_replies(["confirm"], None, "en", has_budget=True)]
    without = [c["label"] for c in quick_replies(["confirm"], None, "en", has_budget=False)]
    assert "Budget is flexible" in with_b and without == ["Yes, that's right", "Change something"]


def test_what_we_cannot_do_is_never_said_through_the_wording_model(client):
    """The model once answered 'do you deliver to Abu Dhabi?' with 'We do deliver to Abu Dhabi'. These messages are fixed text."""
    v = begin(client, "hello, do you deliver to Abu Dhabi?")
    bodies = outs(v)
    assert bodies[0] == ("I can't help with that here, but the jeweller can. I can price custom jewellery and show you stock pieces.")
    assert not any("deliver" in b.lower() for b in bodies[1:]), bodies  # and the next question does not answer it either
    v = say(client, v, "a ring please")
    v = say(client, v, "what is the weather today")
    assert outs(v)[-2] == bodies[0] and "weather" not in outs(v)[-1].lower()


def test_a_customer_who_writes_after_being_handed_to_the_jeweller_gets_an_acknowledgement(client):
    v = say(client, begin(client, "18K rose gold ring size 12"), "can I talk to a person")
    assert v["waiting"] == "jeweller"
    v = say(client, v, "hello? anyone there")
    assert outs(v)[-1] == "Noted. The jeweller already has your request and will contact you shortly."


def test_two_karats_are_read_back_as_a_ring_in_both():
    from app.spec.schema import Attr, Spec
    from app.tools.stock import _summary
    sp = Spec()
    sp.piece_type = Attr(value="ring", confidence=1.0)
    sp.colour = Attr(value="rose", confidence=1.0)
    sp.karat_options = [9, 18]
    assert _summary(sp, "en") == "a rose gold ring in 9K and 18K"
