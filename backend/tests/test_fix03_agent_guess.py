"""Fix 3 (F1.3): a stone type the agent or the photo guessed is never confirmed by the customer answering something else."""
import json
from decimal import Decimal as D

from app.config import Settings
from app.db.models import Outbox
from app.llm.fake import FakeLLM
from app.planner.loop import customer_reply, start_case
from app.spec.extract import extract
from tests.test_photo import YELLOW, png, ring_image

S = Settings()
FIRST = "I love this ring, can the centre stone be a bit smaller? Budget around AED 5,000."


def ruby_llm():
    """A vision model that guesses 'ruby' for the pink centre stone: the customer never said what it is."""
    def fn(system, user):
        if '"draft"' in user:
            return json.dumps({"text": "Certainly. " + json.loads(user)["draft"]})
        return json.dumps({"piece_type": "ring", "colour": "rose", "stones": [{"type": "ruby", "role": "center"}]})
    return FakeLLM(fn)


def questions(db):
    return [m.body for m in db.query(Outbox).filter_by(kind="question").order_by(Outbox.id)]


def start_case1(ctx, tmp_path):
    p = tmp_path / "pink.png"
    p.write_bytes(png(ring_image(YELLOW, stones=6)))
    ctx.llm = ruby_llm()
    return start_case(ctx, FIRST, image_path=str(p))


def test_the_agent_never_states_an_unconfirmed_stone_type_as_fact(ctx, db, tmp_path):
    st = start_case1(ctx, tmp_path)
    st = customer_reply(ctx, st.case_id, "18K, size 12")
    asked = questions(db)
    # F1.3: "a ruby of about 1 carat would fit..." was said as fact. Now the type is its own question, asked first.
    assert not any("ruby of about" in q.lower() or "a ruby" in q.lower() and "about" in q.lower() for q in asked[:-1])
    assert "stone_type" in st.pending_fields and "stone_carat" not in st.pending_fields
    assert "ruby" in asked[-1].lower() and "different stone" in asked[-1].lower()  # offered as a question
    assert st.suggestion is None  # no budget-fitted size is suggested for an unconfirmed stone


def test_tapping_a_carat_chip_does_not_confirm_the_stone_type(ctx, db, tmp_path):
    st = start_case1(ctx, tmp_path)
    st = customer_reply(ctx, st.case_id, "18K, size 12")
    st = customer_reply(ctx, st.case_id, "0.5 carat")  # answers the size, not the type
    c = st.spec.centre_stone()
    assert c.carat_each == D("0.5") and c.p("carat").source == "customer_answer" and c.p("carat").confidence == 1.0
    # the type is still the photo's guess, not customer_answer at 1.0 (the live bug)
    assert c.type == "ruby" and c.p("type").source == "photo" and c.p("type").confidence < 0.75
    assert "stone_type" in st.pending_fields  # and it is asked again


def test_only_an_explicit_answer_confirms_the_type(ctx, db, tmp_path):
    st = start_case1(ctx, tmp_path)
    st = customer_reply(ctx, st.case_id, "18K, size 12")
    st = customer_reply(ctx, st.case_id, "it's a pink sapphire I think")
    c = st.spec.centre_stone()
    assert c.type == "sapphire" and c.p("type").hedged  # a hedged answer is still unconfirmed
    st = customer_reply(ctx, st.case_id, "yes")
    c = st.spec.centre_stone()
    assert c.type == "sapphire" and c.p("type").confidence == 1.0 and c.p("type").source == "customer_answer"


def test_a_yes_to_the_type_question_confirms_the_type_only(ctx, db, tmp_path):
    st = start_case1(ctx, tmp_path)
    st = customer_reply(ctx, st.case_id, "18K, size 12")
    st = customer_reply(ctx, st.case_id, "yes")
    c = st.spec.centre_stone()
    assert c.type == "ruby" and c.p("type").confidence == 1.0 and c.p("carat").confidence == 0.0  # nothing else was confirmed
    assert "stone_carat" in st.pending_fields and st.suggestion  # now the fitted size is offered, naming the confirmed type
    assert "ruby" in questions(db)[-1].lower()


def test_accepting_the_suggested_size_does_not_confirm_anything_else(ctx, db, tmp_path):
    st = start_case1(ctx, tmp_path)
    st = customer_reply(ctx, st.case_id, "18K, size 12")
    st = customer_reply(ctx, st.case_id, "yes")  # type confirmed
    colour_before = st.spec.colour.confidence
    st = customer_reply(ctx, st.case_id, "yes")  # the size
    assert st.spec.colour.confidence == colour_before and st.spec.colour.source.value != "customer_answer"
    assert st.spec.centre_stone().p("carat").source == "customer_answer"


def test_the_model_is_told_to_say_unknown_when_it_cannot_tell():
    from app.spec.extract import SYSTEM_PROMPT
    assert '"unknown"' in SYSTEM_PROMPT and "never guess" in SYSTEM_PROMPT


def test_an_unknown_centre_stone_type_is_asked_not_priced():
    llm = FakeLLM([json.dumps({"piece_type": "ring", "stones": [{"type": "unknown", "role": "center"}]})])
    sp = extract("like this photo", llm=llm, settings=S, image=b"x").spec
    assert sp.is_missing("stone_type") and "stone_type" in sp.needs_question()
    from app.tools.impl import spec_to_request
    assert spec_to_request(sp, None, None, None).stones == []  # never priced as an unknown stone


def test_the_unconfirmed_stone_is_called_the_centre_stone_in_the_size_question(ctx, db, tmp_path):
    st = start_case1(ctx, tmp_path)
    st = customer_reply(ctx, st.case_id, "18K, size 12")
    for reply in ("not sure", "dunno"):  # the customer will not say what it is: the asks run out
        st = customer_reply(ctx, st.case_id, reply)
    assert st.spec.centre_stone().p("type").confidence < 0.75  # never silently upgraded
    carat_q = [q for q in questions(db) if "carat" in q.lower() and "centre stone" in q.lower()]
    assert not any("ruby of about" in q.lower() for q in questions(db))
