"""Fix 10 (F3.5): "3 stones instead of the photo's 5" is the customer's modification request, not a reading of the photo."""
from decimal import Decimal as D

from app.api.views import quote_detail  # noqa: F401  (the view is exercised through spec_rows below)
from app.api.views import spec_rows
from app.config import Settings
from app.spec.extract import extract
from tests.test_photo import YELLOW, png, ring_image

S = Settings()
TEXT = "مقاس 14، وش يصير لو حطينا 3 فصوص فقط بدل اللي بالصورة؟"


def with_photo(tmp_path, text=TEXT, stones=5):
    p = tmp_path / "band.png"
    p.write_bytes(png(ring_image(YELLOW, stones=stones)))
    return extract(text, llm=None, settings=S, image=p.read_bytes(), reference_images=[str(p)]).spec


def test_the_requested_count_is_kept_apart_from_what_the_photo_shows(tmp_path):
    sp = with_photo(tmp_path)
    n = sp.photo.visible_stones
    assert n and n != 3  # the synthetic photo shows a different number of stones than the 3 asked for
    assert sp.stone_count_change.value == 3 and sp.stone_count_change.source.value == "customer_modification"
    side = [s for s in sp.stones.value if s.role == "side"]
    assert len(side) == 1 and side[0].count == 3 and side[0].p("count").source == "customer_modification"
    assert sp.photo.visible_stones == n  # the photo reading itself is untouched
    assert "customer_change:stone_count" in sp.flags


def test_the_jeweller_sees_both_numbers(tmp_path):
    sp = with_photo(tmp_path)
    rows = {r["field"]: r for r in spec_rows(sp, 0.75)}
    r = rows["stone_count_change"]
    assert "3 side stones requested" in r["value"] and f"photo shows {sp.photo.visible_stones}" in r["value"]
    assert r["source"] == "customer_modification"


def test_no_change_is_recorded_when_the_counts_agree_or_there_is_no_photo(tmp_path):
    assert not with_photo(tmp_path, text="18K ring with 5 small diamonds only", stones=5).stone_count_change.present \
        or with_photo(tmp_path, text="18K ring with 5 small diamonds only", stones=5).photo.visible_stones != 5
    no_photo = extract("18K ring, 3 diamonds only", llm=None, settings=S).spec
    assert not no_photo.stone_count_change.present
    assert [s.p("count").source for s in no_photo.stones.value] == ["text"]


def test_the_requested_stones_are_asked_for_their_carat(tmp_path):
    sp = with_photo(tmp_path)
    assert "side_stone_carat" in sp.needs_question(0.6) or "side_stone_type" in sp.needs_question(0.6)
    after = extract("0.02 carat each", llm=None, settings=S, existing=sp, answering_field="side_stone_carat").spec
    assert after.stone_count_change.value == 3  # still recorded after later answers
    assert [s for s in after.stones.value if s.role == "side"][0].carat_each == D("0.02")
