"""Fix 4 (F1.6, F2.1): the photo colour check returned null for every photo, and never compared photo with text."""
from pathlib import Path

import cv2
import numpy as np
import pytest

from app.config import Settings
from app.planner.loop import start_case
from app.spec.extract import extract
from app.spec.photo import analyze_photo
from tests.test_photo import png

S = Settings()
DATA = Path(__file__).resolve().parents[2] / "test-data"
real = pytest.mark.skipif(not (DATA / "1.jpg").exists(), reason="real test photos not present")
ROSE, SILVER = (115, 130, 205), (170, 170, 175)  # BGR


def read(n):
    return (DATA / f"{n}.jpg").read_bytes()


# ------------------------------------------------------------------ real photos (test-data/1.jpg, 2.jpg, 3.jpg)
@real
def test_photo1_rose_gold_with_a_white_diamond_halo_is_rose_not_unclear():
    r = analyze_photo(read(1))
    assert r.metal_colour == "rose" and r.tones == ["rose"] and r.colour_confidence == 0.6
    assert not any("mixed or unclear" in w for w in r.warnings)  # was the warning on EVERY photo
    assert r.visible_stones and r.visible_stones >= 8


@real
def test_photo2_is_read_as_two_tone_rose_and_white():
    r = analyze_photo(read(2))
    assert r.metal_colour == "two_tone" and set(r.tones) == {"rose", "white"}
    assert r.tone_share["white"] >= 0.3 and r.tone_share["rose"] >= 0.3
    assert any("two-tone" in n for n in r.notes)


@real
def test_photo3_thin_rose_gold_band_on_fabric_is_rose():
    r = analyze_photo(read(3))
    assert r.metal_colour == "rose" and r.tones == ["rose"] and not r.warnings


@real
def test_case2_full_rose_gold_text_against_the_two_tone_photo_raises_a_conflict_not_silent_trust():
    text = "Something like this but in full rose gold, no white gold parts. For an anniversary, nothing specific in mind for price."
    sp = extract(text, llm=None, settings=S, image=read(2)).spec
    assert sp.colour.value == "rose" and sp.colour.source.value == "text"  # the customer's words win...
    assert "photo:colour_conflict" in sp.flags  # ...but the difference is never silent
    assert "white gold" in sp.photo_conflict() and "rose gold" in sp.photo_conflict()


@real
def test_case1_and_3_photos_agree_with_a_rose_gold_request_so_no_conflict():
    for n, text in ((1, "I love this one, in rose gold please"), (3, "نفس هذا الخاتم ذهب وردي")):
        sp = extract(text, llm=None, settings=S, image=read(n)).spec
        assert sp.colour.value == "rose" and "photo:colour_conflict" not in sp.flags


# ------------------------------------------------------------------ synthetic: the same behaviour without the real files
def band(colour, stones=0, size=420, second=None):
    img = np.full((size, size, 3), 255, np.uint8)
    cv2.ellipse(img, (size // 2, int(size * 0.62)), (170, 170), 0, 0, 360, colour, 34)
    if second:
        cv2.ellipse(img, (size // 2, int(size * 0.62)), (136, 136), 0, 0, 360, second, 34)
    for i in range(stones):  # white halo diamonds
        x = int(size * (0.3 + 0.4 * i / max(stones - 1, 1)))
        cv2.circle(img, (x, int(size * 0.22)), 14, (250, 248, 246), -1)
        cv2.circle(img, (x, int(size * 0.22)), 14, (150, 145, 140), 2)
    return png(img)


def test_a_rose_ring_with_a_white_halo_is_rose_the_diamonds_are_not_white_metal():
    r = analyze_photo(band(ROSE, stones=8))
    assert r.metal_colour == "rose" and r.tones == ["rose"]


def test_a_ring_with_two_different_metals_is_two_tone():
    r = analyze_photo(band(ROSE, second=SILVER))
    assert r.metal_colour == "two_tone" and set(r.tones) == {"rose", "white"}


def test_a_two_tone_photo_does_not_force_a_single_colour_and_leaves_the_choice_to_the_customer():
    sp = extract("a ring like this", llm=None, settings=S, image=band(ROSE, second=SILVER)).spec
    assert not sp.colour.present and "colour" in sp.needs_question()
    assert "photo:two_tone" in sp.flags


def test_a_firm_text_colour_that_disagrees_with_a_single_tone_photo_is_also_flagged():
    sp = extract("in white gold please", llm=None, settings=S, image=band(ROSE)).spec
    assert sp.colour.value == "white" and "photo:colour_conflict" in sp.flags
    assert "rose gold" in sp.photo_conflict()


def test_a_colour_read_from_the_photo_is_never_a_conflict_with_itself():
    sp = extract("a ring like this", llm=None, settings=S, image=band(ROSE)).spec
    assert sp.colour.value == "rose" and sp.colour.source.value == "photo" and "photo:colour_conflict" not in sp.flags


def test_the_jeweller_gets_the_conflict_text(ctx, db, tmp_path):
    from app.api.views import quote_detail
    from app.db.models import QuoteRow
    p = tmp_path / "two.png"
    p.write_bytes(band(ROSE, second=SILVER))
    st = start_case(ctx, "18K ring size 12 with a 0.5 carat diamond, in full rose gold, no white gold", image_path=str(p))
    d = quote_detail(ctx, db.get(QuoteRow, st.quote_id))
    assert d["photo"]["conflict"] and "white gold" in d["photo"]["conflict"]
    assert "photo:colour_conflict" in d["flags"] and d["needs_close_look"]
