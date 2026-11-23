"""F2-1 / F2-2: a placeholder count ("the 1 stones") must never be printed, and never read back as a customer request."""
import json

from app.config import Settings
from app.db.models import Outbox
from app.llm.fake import FakeLLM
from app.planner.loop import customer_reply, start_case
from app.spec.extract import extract
from tests.test_photo import YELLOW, png, ring_image

S = Settings()
FIRST = "Like this ring with the pave band, 18K rose gold, the centre diamond about half a carat"


def llm(count):
    def fn(system, user):
        if '"draft"' in user:
            return json.dumps({"text": json.loads(user)["draft"]})
        stone = {"type": "diamond", "role": "side"}
        if count is not None:
            stone["count"] = count
        return json.dumps({"piece_type": "ring", "stones": [{"type": "diamond", "count": 1, "role": "center"}, stone]})
    return FakeLLM(fn)


def photo(tmp_path):
    p = tmp_path / "pave.png"
    p.write_bytes(png(ring_image(YELLOW, stones=11)))
    return p


def questions(db):
    return [m.body for m in db.query(Outbox).filter_by(kind="question").order_by(Outbox.id)]


def test_a_model_default_count_is_not_a_customer_change(tmp_path):
    for count in (None, 1):  # the model omitted the count, or filled in its default of 1
        p = photo(tmp_path)
        sp = extract(FIRST, llm=llm(count), settings=S, image=p.read_bytes(), reference_images=[str(p)]).spec
        assert not sp.stone_count_change.present, count
        assert "customer_change:stone_count" not in sp.flags
        side = [s for s in sp.stones.value if s.role == "side"][0]
        assert side.p("count").source != "customer_modification"


def test_no_question_prints_a_count_nobody_gave(ctx, db, tmp_path):
    p = photo(tmp_path)
    ctx.llm = llm(None)
    st = start_case(ctx, FIRST, image_path=str(p))
    for reply in ("18K, size 7", "yes diamonds", "maybe 0.02?"):
        st = customer_reply(ctx, st.case_id, reply)
    asked = " ".join(questions(db))
    assert "the 1 stones" not in asked and "of the 1 " not in asked and "1 centre stone" not in asked
    assert not st.spec.stone_count_change.present


def test_the_question_is_generic_until_a_count_exists():
    from app.spec.schema import Spec, StoneSpec
    from app.tools.impl import _part
    sp = Spec()
    side = StoneSpec(type="diamond", count=1, role="side")
    side.set_field("type", 1.0, "customer_answer")  # type answered; the count is only the placeholder default
    sp.stones.value, sp.stones.confidence = [side], 1.0
    for field in ("side_stone_type", "side_stone_carat"):
        name, slots = _part(field, sp, "en", None)
        assert name.endswith("_generic") and "count" not in slots, (field, name, slots)
    side.set_field("count", 0.6, "photo")  # once a count exists the numbered wording is allowed again
    name, slots = _part("side_stone_carat", sp, "en", None)
    assert name == "ask_side_stone_carat_one" and "count" not in slots  # ... and one stone is asked about in the singular
    side.count = 3
    assert _part("side_stone_carat", sp, "en", None)[1].get("count") == 3


def test_a_count_the_customer_states_is_still_recorded(tmp_path):
    p = photo(tmp_path)
    sp = extract("18K ring, 3 diamond side stones instead of the ones in the photo", llm=None, settings=S,
                 image=p.read_bytes(), reference_images=[str(p)]).spec
    assert sp.stone_count_change.value == 3 and sp.stone_count_change.source.value == "customer_modification"
