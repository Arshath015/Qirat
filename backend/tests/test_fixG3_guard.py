"""Out-of-scope and unreadable messages: one short line and choices to tap, never a repeated question or silence."""
import pytest

from app.planner import guard
from tests.test_stock_choice_api import begin, client, say  # noqa: F401  (client is a fixture)

JW = {"Authorization": "Bearer test-token"}


@pytest.mark.parametrize("text,kind", [
    ("do you deliver to Abu Dhabi?", "unsupported"), ("can I get a discount", "unsupported"), ("what is your return policy", "unsupported"),
    ("where are you located", "unsupported"), ("can you repair my old chain", "unsupported"), ("هل لديكم توصيل", "unsupported"),
    ("I want to talk to a human", "human"), ("can I speak to the jeweller please", "human"), ("call me", "human"),
    ("أريد التحدث مع الصائغ", "human"),
    ("18K rose gold ring", None), ("a ring with free delivery", None), ("size 7", None), ("yes", None), ("maybe 18 or 21", None),
])
def test_classify(text, kind):
    assert guard.classify(text) == kind


def labels(v):
    return [c["label"] for c in v["quick_replies"]]


def outs(v):
    return [m["body"] for m in v["messages"] if m["direction"] == "out"]


def test_an_out_of_scope_question_gets_one_short_line_the_question_again_and_two_choices(client):
    v = begin(client, "hello")
    v = say(client, v, "do you deliver to Abu Dhabi?")
    bodies = outs(v)
    assert bodies[-2].startswith("I can't help with that here")
    assert "?" in bodies[-1]  # the open question is asked again, right after
    assert "See stock pieces" in labels(v) and "Talk to the jeweller" in labels(v)
    assert v["waiting"] == "customer"


def test_tapping_see_stock_pieces_shows_them(client):
    v = begin(client, "18K rose gold ring")
    v = say(client, v, "can I get a discount?")
    tap = next(c for c in v["quick_replies"] if c["label"] == "See stock pieces")["value"]
    v = say(client, v, tap, stock_browse=True)
    assert any(m["kind"] == "stock_options" for m in v["messages"]) or v["pending_fields"] in (["stock_pick"], ["stock_choice"])


def test_asking_for_a_person_tells_them_so_and_flags_the_case_for_the_jeweller(client):
    v = begin(client, "18K rose gold ring")
    v = say(client, v, "I want to talk to a human")
    assert outs(v)[-1] == "Of course. I've asked the jeweller to contact you."
    assert v["waiting"] == "jeweller"
    att = client.get("/api/jeweller/queue", headers=JW).json()["needs_attention"]
    assert len(att) == 1 and "talk to the jeweller" in att[0]["reason"]


def test_unreadable_replies_get_sorry_plus_the_question_plus_choices_then_the_jeweller_is_asked_after_three(client):
    v = begin(client, "hello there")
    for _ in range(2):
        v = say(client, v, "asdf qwer zxcv")
        assert "Sorry, I didn't catch that." in outs(v)[-2:], outs(v)[-3:]
        assert "Talk to the jeweller" in labels(v) and v["waiting"] == "customer"
    v = say(client, v, "asdf qwer zxcv")
    assert outs(v)[-1].startswith("I'm having trouble understanding") and v["waiting"] == "jeweller"


def test_a_real_answer_resets_the_unclear_count_and_small_talk_is_not_called_unclear(client):
    v = begin(client, "hello there")
    v = say(client, v, "asdf qwer")
    v = say(client, v, "a ring please")  # an answer: progress
    v = say(client, v, "zzzz qqqq")
    assert sum(b == "Sorry, I didn't catch that." for b in outs(v)) == 2 and v["waiting"] == "customer"
    v = say(client, v, "thanks")
    assert sum(b == "Sorry, I didn't catch that." for b in outs(v)) == 2


def test_a_message_at_the_start_that_is_out_of_scope_is_answered_before_the_first_question(client):
    v = begin(client, "do you deliver to Sharjah?")
    bodies = outs(v)
    assert bodies[0].startswith("I can't help with that here") and len(bodies) >= 2


def test_the_arabic_messages_and_choices(client):
    v = begin(client, "هل لديكم توصيل؟")
    assert outs(v)[0].startswith("لا أستطيع المساعدة")
    assert "التحدث مع الصائغ" in labels(v)
