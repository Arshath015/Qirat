"""Photo reading with real (synthetic) images: no mocks of OpenCV."""
import cv2
import numpy as np
import pytest

from app.approval.service import approve
from app.config import Settings
from app.planner.loop import customer_reply, resume, start_case
from app.spec.extract import extract
from app.spec.photo import analyze_photo
from app.tools import call_tool

S = Settings()
YELLOW, ROSE, SILVER = (55, 175, 212), (115, 130, 205), (155, 150, 150)  # BGR


def ring_image(colour_bgr, stones=0, size=420, bg=255):
    img = np.full((size, size, 3), bg, np.uint8)
    cv2.ellipse(img, (size // 2, int(size * 0.6)), (int(size * 0.28), int(size * 0.28)), 0, 0, 360, colour_bgr, 34)
    for i in range(stones):
        x = int(size * (0.28 + 0.44 * i / max(stones - 1, 1))) if stones > 1 else size // 2
        cv2.circle(img, (x, int(size * 0.28)), 13, (235, 225, 220), -1)
        cv2.circle(img, (x, int(size * 0.28)), 13, (150, 140, 130), 2)
    return img


def png(img) -> bytes:
    ok, buf = cv2.imencode(".png", img)
    assert ok
    return buf.tobytes()


@pytest.mark.parametrize("bgr, expected", [(YELLOW, "yellow"), (ROSE, "rose"), (SILVER, "white")])
def test_metal_colour_is_read_from_the_photo(bgr, expected):
    r = analyze_photo(png(ring_image(bgr)))
    assert r.available and r.metal_colour == expected and r.colour_confidence == 0.6
    assert any("lighting" in n for n in r.notes)


def test_visible_stones_are_counted():
    r = analyze_photo(png(ring_image(YELLOW, stones=5)))
    assert r.visible_stones is not None and 3 <= r.visible_stones <= 8
    assert analyze_photo(png(ring_image(YELLOW, stones=0))).visible_stones in (0, 1)


def test_bad_inputs_are_reported_not_raised():
    assert not analyze_photo(None).available
    assert "could not be read" in analyze_photo(b"not an image").warnings[0]
    assert "too small" in analyze_photo(png(np.zeros((40, 40, 3), np.uint8))).warnings[0]
    blank = analyze_photo(png(np.full((300, 300, 3), 255, np.uint8)))
    assert blank.metal_colour is None and blank.warnings  # nothing to read, and it says so


def test_a_photo_colour_is_used_only_when_the_customer_gave_none():
    photo = png(ring_image(YELLOW))
    res = extract("ring size 12", llm=None, settings=S, image=photo)
    assert res.spec.colour.value == "yellow" and res.spec.colour.source.value == "photo"
    assert res.spec.colour.confidence == 0.6 and "low_confidence:colour" in res.spec.flags
    res2 = extract("ring in rose gold", llm=None, settings=S, image=photo)
    assert res2.spec.colour.value == "rose" and res2.spec.colour.source.value == "text"  # the words win


def test_photo_stones_the_customer_did_not_mention_are_flagged_for_the_jeweller():
    res = extract("ring in 18K yellow gold", llm=None, settings=S, image=png(ring_image(YELLOW, stones=5)))
    assert "photo:side_stones_unconfirmed" in res.spec.flags  # kept as a low-confidence side-stone entry, not priced


def test_extract_spec_tool_reads_the_stored_photo(ctx, tmp_path):
    p = tmp_path / "ref.png"
    p.write_bytes(png(ring_image(ROSE)))
    out = call_tool("extract_spec", ctx, {"text": "ring 18K size 12", "image_path": str(p)})
    assert out.spec.colour.value == "rose" and out.spec.photo.available and out.spec.photo.notes
    assert out.spec.reference_images == [p.as_posix()]


def test_photo_in_a_later_reply_is_read_too(ctx, db, tmp_path):
    st = start_case(ctx, "18K ring size 12")  # colour missing: asks for it
    assert st.pending_fields and "colour" in st.pending_fields
    p = tmp_path / "later.png"
    p.write_bytes(png(ring_image(YELLOW)))
    st = customer_reply(ctx, st.case_id, "like this photo", image_path=str(p))
    assert st.spec.colour.value == "yellow" and st.spec.photo.available


def test_photo_only_request_starts_a_conversation(ctx, db, tmp_path):
    p = tmp_path / "only.png"
    p.write_bytes(png(ring_image(YELLOW)))
    st = start_case(ctx, "", image_path=str(p))
    assert st.spec.colour.value == "yellow" and st.waiting == "customer"
    assert "piece_type" in st.pending_fields or "karat" in st.pending_fields  # karat is never guessed from a photo


def test_the_jeweller_sees_what_was_read_from_the_photo(ctx, db, tmp_path):
    from app.api.views import quote_detail
    p = tmp_path / "ref.png"
    p.write_bytes(png(ring_image(ROSE, stones=3)))
    st = start_case(ctx, "ring 18K size 12", image_path=str(p))
    d = quote_detail(ctx, db.get(__import__("app.db.models", fromlist=["QuoteRow"]).QuoteRow, st.quote_id))
    assert d["photo"]["available"] and d["photo"]["notes"]


def test_customer_is_told_what_was_read_from_the_photo_and_can_correct_it(ctx, db, tmp_path):
    from app.db.models import Outbox
    p = tmp_path / "ref.png"
    p.write_bytes(png(ring_image(ROSE)))
    st = start_case(ctx, "ring 18K size 12", image_path=str(p))
    msg = db.query(Outbox).filter_by(kind="status").first().body
    assert "rose gold" in msg and "not right" in msg
    st = customer_reply(ctx, st.case_id, "it is white gold")  # the customer's correction wins
    assert st.spec.colour.value == "white" and st.spec.colour.source.value in ("text", "customer_answer")


def test_shipped_sample_photos_are_read_correctly():
    from pathlib import Path
    root = Path(__file__).resolve().parents[2] / "samples"
    rose = analyze_photo((root / "ring_rose_gold_3_stones.png").read_bytes())
    plain = analyze_photo((root / "ring_yellow_gold_plain.png").read_bytes())
    assert rose.metal_colour == "rose" and rose.visible_stones and plain.metal_colour == "yellow"


def test_the_analysis_returns_boxes_for_the_piece_the_metal_and_each_stone():
    r = analyze_photo(png(ring_image(ROSE, stones=3)))
    kinds = [a["kind"] for a in r.annotations]
    assert "piece" in kinds and "metal" in kinds and kinds.count("stone") + kinds.count("centre_stone") == 3
    for a in r.annotations:  # every box lies inside the image, as fractions
        assert 0 <= a["x"] <= 1 and 0 <= a["y"] <= 1 and a["w"] > 0 and a["h"] > 0
        assert a["x"] + a["w"] <= 1.0001 and a["y"] + a["h"] <= 1.0001
        assert a["field"] and a["label"]
    metal = next(a for a in r.annotations if a["kind"] == "metal")
    assert metal["tone"] == "rose"


def test_many_small_stones_also_get_one_box_around_the_group_and_a_photo_without_stones_has_none():
    many = analyze_photo(png(ring_image(YELLOW, stones=7)))
    assert any(a["kind"] == "stone_cluster" for a in many.annotations)
    none = analyze_photo(png(ring_image(YELLOW, stones=0)))
    assert not any(a["kind"] in ("stone", "centre_stone", "stone_cluster") for a in none.annotations)
    assert analyze_photo(None).annotations == []
