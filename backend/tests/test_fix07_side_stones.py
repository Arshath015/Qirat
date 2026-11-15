"""Fix 7 (F3.3): carat is asked for side-only stones too, before any price is attempted."""
from decimal import Decimal as D

from app.config import Settings
from app.db.models import Case, Outbox
from app.planner.loop import customer_reply, start_case
from app.spec.extract import extract
from tests.test_photo import YELLOW, png, ring_image

S = Settings()
CASE3 = "مقاس 14، وش يصير لو حطينا 3 فصوص فقط بدل اللي بالصورة؟"
CASE3_AR_KARAT = "ما أدري، يمكن 18؟ والميزانية ما حددتها"


def questions(db):
    return [m.body for m in db.query(Outbox).filter_by(kind="question").order_by(Outbox.id)]


def photo(tmp_path):
    p = tmp_path / "ring.png"
    p.write_bytes(png(ring_image(YELLOW, stones=5)))
    return str(p)


def test_side_only_stones_are_read_without_a_phantom_centre_stone():
    sp = extract("18K ring, 3 diamonds only", llm=None, settings=S).spec
    assert [s.role for s in sp.stones.value] == ["side"] and sp.stones.value[0].count == 3
    ar = extract("3 فصوص فقط", llm=None, settings=S).spec
    assert [s.role for s in ar.stones.value] == ["side"] and ar.stones.value[0].count == 3


def test_case3_arabic_asks_for_the_side_stones_before_any_price(ctx, db, tmp_path):
    st = start_case(ctx, CASE3, image_path=photo(tmp_path))
    assert st.pending_fields == ["piece_type"]
    st = customer_reply(ctx, st.case_id, "خاتم")
    st = customer_reply(ctx, st.case_id, CASE3_AR_KARAT)
    assert st.pending_fields == ["karat"]  # the hedged "maybe 18?" is not settled, so it is read back
    st = customer_reply(ctx, st.case_id, "نعم")
    for _ in range(3):  # colour and the side stones, one question at a time
        if any(f in st.pending_fields for f in ("side_stone_type", "side_stone_carat")):
            break
        st = customer_reply(ctx, st.case_id, "ذهب وردي")
    pending = st.pending_fields
    assert any(f in pending for f in ("side_stone_type", "side_stone_carat")), pending
    assert st.price_failure is None and "Carat weight needed" not in str(st.price_failure)
    assert db.get(Case, st.case_id).status != "needs_attention"
    assert not any(m.kind == "quote" for m in db.query(Outbox).all())  # nothing priced yet


def test_the_side_stone_questions_are_asked_in_order_then_it_prices(ctx, db, tmp_path):
    st = start_case(ctx, "18K ring size 12 with 3 stones only", image_path=None)
    assert "side_stone_type" in st.pending_fields
    st = customer_reply(ctx, st.case_id, "diamonds")
    assert st.spec.centre_stone() is None  # "diamonds" typed the side stones; it did not invent a centre stone
    side = [s for s in st.spec.stones.value if s.role == "side"][0]
    assert side.type == "diamond" and side.p("type").source == "customer_answer"
    assert "side_stone_carat" in st.pending_fields
    st = customer_reply(ctx, st.case_id, "0.02 carat each")
    side = [s for s in st.spec.stones.value if s.role == "side"][0]
    assert side.carat_each == D("0.02") and "side_stone_carat" not in st.pending_fields
    assert st.price_failure is None


def test_a_hedged_side_carat_is_asked_again(ctx, db, tmp_path):
    st = start_case(ctx, "18K ring size 12 with 3 diamonds only", image_path=None)
    st = customer_reply(ctx, st.case_id, "maybe 0.03?")
    side = [s for s in st.spec.stones.value if s.role == "side"][0]
    assert side.p("carat").confidence < 0.6 and "side_stone_carat" in st.pending_fields
