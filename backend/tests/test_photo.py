"""Photo reading with real (synthetic) images: no mocks of OpenCV."""
import json

import cv2
import numpy as np
import pytest

from app.approval.service import approve
from app.config import Settings
from app.llm.fake import FakeLLM
from app.planner.loop import customer_reply, resume, start_case
from app.spec.extract import extract
from app.spec.photo import _grabcut_piece_mask, analyze_photo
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


def ring_image_with_textured_background():
    size = 420
    rng = np.random.default_rng(11)
    y, x = np.mgrid[:size, :size]
    texture = (14 * np.sin(y / 13) + 10 * np.sin((x + y) / 29) + rng.normal(0, 7, (size, size))).astype(np.int16)
    img = np.empty((size, size, 3), np.uint8)
    for channel, base in enumerate((185, 205, 225)):
        img[:, :, channel] = np.clip(base + texture, 0, 255)
    cv2.ellipse(img, (210, 245), (105, 80), 0, 0, 360, (45, 155, 205), 16)
    cv2.circle(img, (210, 165), 25, (150, 25, 30), -1)
    cv2.circle(img, (210, 165), 9, (235, 235, 240), -1)
    cv2.circle(img, (32, 32), 14, (130, 145, 165), 2)
    cv2.circle(img, (388, 388), 14, (130, 145, 165), 2)
    return img


def ring_image_on_folded_fabric():
    size = 393
    y, x = np.mgrid[:size, :size]
    rng = np.random.default_rng(1)
    texture = (20 * np.sin(y / 17) + 13 * np.sin((x + y) / 37) + rng.normal(0, 7, (size, size))).astype(np.int16)
    img = np.empty((size, size, 3), np.uint8)
    for channel, base in enumerate((160, 180, 200)):
        img[:, :, channel] = np.clip(base + texture, 0, 255)
    for fold in (65, 285):
        shadow = np.exp(-((y - fold) / 4) ** 2)[:, :, None] * 30
        img = np.clip(img.astype(np.int16) - shadow, 0, 255).astype(np.uint8)
    cv2.ellipse(img, (200, 210), (75, 50), 0, 0, 360, (185, 180, 185), 12)
    cv2.circle(img, (200, 160), 21, (120, 20, 20), -1)
    cv2.circle(img, (200, 160), 7, (230, 230, 235), -1)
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


def test_reference_image_boxes_ignore_textured_background_and_keep_stones_near_the_piece():
    r = analyze_photo(png(ring_image_with_textured_background()))
    piece = next(a for a in r.annotations if a["kind"] == "piece")
    assert 0.1 < piece["x"] < 0.4 and 0.6 < piece["x"] + piece["w"] < 0.9
    assert 0.2 < piece["y"] < 0.5 and 0.6 < piece["y"] + piece["h"] < 0.9
    stone_annotations = [a for a in r.annotations if a["kind"] in ("stone", "centre_stone")]
    assert len(stone_annotations) == 1
    for a in stone_annotations:
        cx, cy = a["x"] + a["w"] / 2, a["y"] + a["h"] / 2
        assert piece["x"] <= cx <= piece["x"] + piece["w"]
        assert piece["y"] <= cy <= piece["y"] + piece["h"]


def test_vision_model_must_confirm_photo_findings_before_annotations_are_returned():
    llm = FakeLLM([
        json.dumps({"piece_type": "ring"}),
        json.dumps({"piece_box_ok": True, "metal_boxes_ok": True, "metal_colour_ok": True}),
        json.dumps({"stone_marks_ok": True, "stone_count_ok": True}),
    ])
    result = extract("ring 18K yellow gold", llm=llm, settings=S, image=png(ring_image(YELLOW, stones=5)))

    assert result.spec.photo.vision_check == "confirmed"
    assert result.spec.photo.annotations
    assert llm.calls[1]["image"]
    assert llm.calls[2]["image"]
    assert '"annotations"' in llm.calls[1]["user"]


def test_vision_model_disagreement_hides_unconfirmed_photo_annotations():
    llm = FakeLLM([
        json.dumps({"piece_type": "ring"}),
        json.dumps({"piece_box_ok": False, "metal_boxes_ok": True, "metal_colour_ok": True}),
        json.dumps({"stone_marks_ok": True, "stone_count_ok": True}),
    ])
    result = extract("ring", llm=llm, settings=S, image=png(ring_image(YELLOW)))

    assert result.spec.photo.vision_check == "review"
    assert all(a["kind"] != "piece" for a in result.spec.photo.annotations)
    assert any(a["kind"] == "metal" for a in result.spec.photo.annotations)
    assert any("not confirmed" in warning for warning in result.spec.photo.warnings)


def test_unconfirmed_stones_are_hidden_without_hiding_confirmed_piece_and_metal():
    llm = FakeLLM([
        json.dumps({"piece_type": "ring"}),
        json.dumps({"piece_box_ok": True, "metal_boxes_ok": True, "metal_colour_ok": True}),
        json.dumps({"stone_marks_ok": False, "stone_count_ok": False}),
    ])
    result = extract("ring", llm=llm, settings=S, image=png(ring_image(YELLOW, stones=5)))

    kinds = {a["kind"] for a in result.spec.photo.annotations}
    assert result.spec.photo.vision_check == "review"
    assert kinds == {"piece", "metal"}
    assert result.spec.photo.visible_stones is None
    assert all(a["kind"] not in ("stone", "centre_stone", "stone_cluster") for a in result.spec.photo.annotations)


def test_invalid_vision_model_reply_fails_closed():
    llm = FakeLLM([json.dumps({"piece_type": "ring"}), "not json"])
    result = extract("ring", llm=llm, settings=S, image=png(ring_image(YELLOW)))

    assert result.spec.photo.vision_check == "unavailable"
    assert result.spec.photo.annotations == []


def test_saved_quote_photo_can_be_checked_again_without_reuploading(ctx, tmp_path):
    from app.api.deps import Jeweller
    from app.api.jeweller import check_quote_photo

    upload_dir = tmp_path / "uploads"
    upload_dir.mkdir()
    photo_path = upload_dir / "reference.png"
    photo_path.write_bytes(png(ring_image(YELLOW, stones=5)))
    state = start_case(ctx, "18K yellow gold ring size 12", image_path=str(photo_path))
    assert state.quote_id

    ctx.llm = FakeLLM([
        json.dumps({"piece_box_ok": True, "metal_boxes_ok": True, "metal_colour_ok": True}),
        json.dumps({"stone_marks_ok": True, "stone_count_ok": True}),
    ])
    result = check_quote_photo(state.quote_id, ctx, Jeweller("reviewer"))

    assert result["photo"]["vision_check"] == "confirmed"
    assert result["photo"]["annotations"]


def test_grabcut_piece_mask_is_stable_across_opencv_rng_states():
    img = ring_image_on_folded_fabric()
    cv2.setRNGSeed(0)
    first = _grabcut_piece_mask(img, cv2, np)
    cv2.setRNGSeed(7)
    second = _grabcut_piece_mask(img, cv2, np)
    assert np.array_equal(first, second)


def test_many_small_stones_also_get_one_box_around_the_group_and_a_photo_without_stones_has_none():
    many = analyze_photo(png(ring_image(YELLOW, stones=7)))
    assert any(a["kind"] == "stone_cluster" for a in many.annotations)
    none = analyze_photo(png(ring_image(YELLOW, stones=0)))
    assert not any(a["kind"] in ("stone", "centre_stone", "stone_cluster") for a in none.annotations)
    assert analyze_photo(None).annotations == []
