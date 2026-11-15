"""Fix 2 (F1.2, F2.2): a customer's answer about ONE stone never replaces the whole stones array."""
import json
from decimal import Decimal as D

from app.api.views import quote_detail
from app.approval.edit import QuoteEdits, edit_quote
from app.config import Settings
from app.db.models import QuoteRow
from app.llm.fake import FakeLLM
from app.planner.loop import customer_reply, start_case
from app.spec.extract import extract, merge_stones
from app.spec.schema import Attr, Spec, StoneSpec
from tests.test_photo import YELLOW, png, ring_image

S = Settings()


def photo(tmp_path, stones=6, name="halo.png"):
    p = tmp_path / name
    p.write_bytes(png(ring_image(YELLOW, stones=stones)))
    return p


def spec_with_photo_stones(tmp_path, llm=None, text="18K rose gold ring with a diamond centre stone, size 12"):
    p = photo(tmp_path)
    res = extract(text, llm=llm, settings=S, image=p.read_bytes(), reference_images=[str(p)])
    return res.spec


# ------------------------------------------------------------------ photo stones are kept, not lost
def test_photo_side_stones_are_kept_as_their_own_low_confidence_entry(tmp_path):
    sp = spec_with_photo_stones(tmp_path)
    n = sp.photo.visible_stones
    assert n and n >= 3
    side = [s for s in sp.stones.value if s.role == "side"]
    assert len(side) == 1 and side[0].count == n and side[0].type == "unknown"
    assert side[0].p("count").source == "photo" and side[0].p("count").confidence <= 0.4
    assert not side[0].claimed and "photo:side_stones_unconfirmed" in sp.flags


# ------------------------------------------------------------------ the merge
def test_carat_answer_updates_the_centre_stone_only_and_keeps_the_photo_stones(tmp_path):
    sp = spec_with_photo_stones(tmp_path)
    before_side = [s.model_copy(deep=True) for s in sp.stones.value if s.role == "side"]
    after = extract("0.5 carat", llm=None, settings=S, existing=sp, answering_field="stone_carat").spec
    roles = [s.role for s in after.stones.value]
    assert roles.count("center") == 1 and roles.count("side") == 1  # the whole array was REPLACED by one ruby before
    centre = after.centre_stone()
    assert centre.carat_each == D("0.5") and centre.p("carat").source == "customer_answer" and centre.p("carat").confidence == 1.0
    side = next(s for s in after.stones.value if s.role == "side")
    assert side.count == before_side[0].count and side.p("count").confidence <= 0.4 and not side.claimed


def test_an_answer_about_the_carat_does_not_upgrade_the_stone_type(tmp_path):
    llm = FakeLLM([json.dumps({"piece_type": "ring", "stones": [{"type": "ruby", "role": "center"}]})])
    sp = spec_with_photo_stones(tmp_path, llm=llm, text="I love this one, can the centre stone be smaller?")
    centre = sp.centre_stone()
    assert centre.type == "ruby" and centre.p("type").source == "photo" and centre.p("type").confidence == 0.6
    after = extract("0.5 carat", llm=None, settings=S, existing=sp, answering_field="stone_carat").spec
    c2 = after.centre_stone()
    assert c2.p("carat").confidence == 1.0
    assert c2.p("type").source == "photo" and c2.p("type").confidence == 0.6  # still only a guess from the photo


def test_a_stone_type_answer_updates_only_the_type(tmp_path):
    sp = spec_with_photo_stones(tmp_path)
    sp2 = extract("0.4 carat", llm=None, settings=S, existing=sp, answering_field="stone_carat").spec
    sp3 = extract("sapphire", llm=None, settings=S, existing=sp2, answering_field="stone_type").spec
    c = sp3.centre_stone()
    assert c.type == "sapphire" and c.carat_each == D("0.4") and c.p("type").confidence == 1.0
    assert any(s.role == "side" for s in sp3.stones.value)


def test_a_weaker_reading_never_overwrites_a_stronger_one():
    old = Attr(value=[StoneSpec(type="diamond", role="center", carat_each=D("0.5"))], confidence=1.0)
    old.value[0].stamp(1.0, "customer_answer")
    new_stone = StoneSpec(type="ruby", role="center", carat_each=D("1"))
    new_stone.stamp(0.6, "photo")
    merged = merge_stones(old, Attr(value=[new_stone], confidence=0.6))
    c = merged.value[0]
    assert c.type == "diamond" and c.carat_each == D("0.5")  # the firm customer answer stays


def test_a_firmer_reading_replaces_a_weaker_one_field_by_field():
    old_s = StoneSpec(type="ruby", role="center")
    old_s.stamp(0.6, "photo")
    new_s = StoneSpec(type="sapphire", role="center", carat_each=D("0.3"))
    new_s.stamp(1.0, "customer_answer")
    c = merge_stones(Attr(value=[old_s], confidence=0.6), Attr(value=[new_s], confidence=1.0)).value[0]
    assert c.type == "sapphire" and c.carat_each == D("0.3") and c.p("type").source == "customer_answer"


# ------------------------------------------------------------------ pricing and the jeweller's view
def test_the_photo_stones_are_not_priced_but_the_quote_and_flags_say_so(ctx, db, tmp_path):
    p = photo(tmp_path)
    st = start_case(ctx, "18K rose gold ring size 12 with a 0.5 carat diamond centre stone", image_path=str(p))
    row = db.get(QuoteRow, st.quote_id)
    n = st.spec.photo.visible_stones
    assert "photo_side_stones_unpriced" in row.flags_json
    note = " ".join(row.quote_json["assumptions"])
    assert f"{n} small stones" in note and "NOT included" in note
    stone_lines = [l for l in row.quote_json["lines"] if l["code"] == "stone"]
    assert len(stone_lines) == 1 and "x0.5ct" in stone_lines[0]["formula"].replace(" ", "")  # only the confirmed centre stone


def test_an_edit_and_a_reprice_keep_the_unpriced_photo_stones_note(ctx, db, tmp_path):
    p = photo(tmp_path)
    st = start_case(ctx, "18K rose gold ring size 12 with a 0.5 carat diamond centre stone", image_path=str(p))
    new = edit_quote(ctx, st.quote_id, "salim", QuoteEdits(sku="__custom__", confirmed_weight_g=D("5.0")))
    assert "photo_side_stones_unpriced" in new.flags_json
    assert "NOT included" in " ".join(new.quote_json["assumptions"])


def test_the_jeweller_sees_the_centre_stone_and_the_photo_stones_on_separate_rows(ctx, db, tmp_path):
    p = photo(tmp_path)
    st = start_case(ctx, "18K rose gold ring size 12 with a 0.5 carat diamond centre stone", image_path=str(p))
    rows = {r["field"]: r for r in quote_detail(ctx, db.get(QuoteRow, st.quote_id))["spec_rows"]}
    assert "diamond" in rows["centre_stone"]["value"] and "0.5 ct" in rows["centre_stone"]["value"]
    side = rows["side_stones"]
    assert "unknown stones" in side["value"] and side["flagged"] and side["source"] == "photo"
    assert side["confidence"] <= 0.4 and rows["centre_stone"]["confidence"] > side["confidence"]


def test_the_full_case1_flow_keeps_the_halo_after_the_carat_chip(ctx, db, tmp_path):
    """C-2026-0003: the photo read 10 stones, the carat chip then collapsed everything to one stone at 1.0."""
    p = photo(tmp_path, stones=8)
    llm = FakeLLM(lambda s, u: json.dumps({"piece_type": "ring", "stones": [{"type": "ruby", "role": "center"}]})
                  if "photo" in u.lower() else "{}")
    ctx.llm = llm
    st = start_case(ctx, "I love this ring, can the centre stone be a bit smaller? Budget around AED 5,000.", image_path=str(p))
    assert any(s.role == "side" for s in st.spec.stones.value)
    st = customer_reply(ctx, st.case_id, "18K, size 12")
    st = customer_reply(ctx, st.case_id, "0.5 carat")
    roles = [s.role for s in st.spec.stones.value]
    assert "side" in roles and "center" in roles  # the halo is still there
    side = next(s for s in st.spec.stones.value if s.role == "side")
    assert not side.claimed and side.p("count").confidence <= 0.4
