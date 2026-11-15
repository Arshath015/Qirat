"""Metal colour matters more than a stone detail: a rose-gold request must not rank a white-gold piece above a rose-gold one."""
from datetime import date

import pytest

from app.config import Settings
from app.inventory.match import COLOUR_MISMATCH_FACTOR, WEIGHTS, match
from app.seed import price_book_rows
from app.spec.extract import extract

BOOK = price_book_rows()
STOCK = {r.sku: r for r in BOOK if r.sku}
ON = date(2026, 11, 15)


def ranking(text):
    spec = extract(text, llm=None, settings=Settings()).spec
    return match(spec, BOOK, on=ON, top_n=100).candidates


def test_the_reported_case_a_rose_gold_ring_request_does_not_put_the_white_gold_band_first():
    ranked = ranking("18K rose gold ring")
    by_sku = {c.sku: c for c in ranked}
    assert STOCK[ranked[0].sku].colour == "rose" and STOCK[ranked[0].sku].piece_type == "ring"
    assert by_sku["SKU-1001"].match_score > by_sku["SKU-1021"].match_score  # the rose-gold solitaire beats the plain white band
    colour = next(a for a in by_sku["SKU-1021"].explanations if a.attribute == "colour")
    assert colour.status == "contradiction"


@pytest.mark.parametrize("text,wanted", [("18K rose gold ring", "rose"), ("18K white gold ring", "white"), ("18K yellow gold ring", "yellow")])
def test_no_ring_of_the_wrong_colour_outranks_a_ring_of_the_right_colour(text, wanted):
    ranked = ranking(text)
    rings = [(STOCK[c.sku].colour, c.match_score) for c in ranked if STOCK[c.sku].piece_type == "ring" and STOCK[c.sku].karat == 18]
    right = [s for colour, s in rings if colour == wanted]
    wrong = [s for colour, s in rings if colour != wanted]
    assert right and wrong
    assert min(right) > max(wrong), f"{wanted}: worst right-colour {min(right)} vs best wrong-colour {max(wrong)}"


def test_a_colour_mismatch_costs_more_than_a_stone_count_or_setting_difference():
    assert WEIGHTS["colour"] > WEIGHTS["stone_carat"] and WEIGHTS["colour"] > WEIGHTS["stone_type"] and WEIGHTS["colour"] > WEIGHTS["setting"]
    assert COLOUR_MISMATCH_FACTOR < 1
    # same request, one piece of the right colour with an unrelated extra stone vs a plain piece of the wrong colour
    ranked = {c.sku: c for c in ranking("18K rose gold ring")}
    assert ranked["SKU-1005"].match_score > ranked["SKU-1021"].match_score  # rose halo (a stone nobody asked for) > white plain band


def test_a_wrong_colour_piece_is_never_an_exact_price_match():
    for c in ranking("18K white gold ring, 0.30 carat diamond")[:5]:
        if STOCK[c.sku].colour != "white":
            assert not c.reliable
