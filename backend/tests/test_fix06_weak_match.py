"""Fix 6 (F2.4): an exact stock price must not come from a high-scoring match on a different kind of piece."""
from decimal import Decimal as D

from app.inventory.match import match, structure_differences
from app.planner.loop import start_case
from app.db.models import QuoteRow
from app.spec.schema import PhotoReading, Source, Spec, StoneSpec
from tests.test_photo import png
from tests.test_photo import ring_image, YELLOW


def case2_spec(stones_in_photo=11, two_tone=True, style="pave channel-set, like this"):
    """C-2026-0004: customer wants 18K rose gold; photo = two-tone, channel-set pave, larger centre diamond."""
    sp = Spec()
    for name, v in (("piece_type", "ring"), ("metal", "gold"), ("karat", 18), ("colour", "rose")):
        a = getattr(sp, name)
        a.value, a.confidence, a.source = v, 0.9, Source.TEXT
    centre = StoneSpec(type="diamond", role="center", carat_each=D("0.5"))
    centre.stamp(1.0, "customer_answer")
    side = StoneSpec(type="unknown", role="side", count=stones_in_photo)
    side.set_field("count", 0.4, "photo")
    sp.stones.value, sp.stones.confidence, sp.stones.source = [centre, side], 0.9, Source.TEXT
    sp.style_notes.value, sp.style_notes.confidence, sp.style_notes.source = style, 0.9, Source.TEXT
    sp.photo = PhotoReading(available=True, metal_colour="two_tone" if two_tone else "rose",
                            tones=["rose", "white"] if two_tone else ["rose"], visible_stones=stones_in_photo)
    return sp.refresh()


def top(spec, book, now):
    return match(spec, book, on=now.date()).candidates[0]


def test_case2_scores_high_against_the_solitaire_but_is_not_an_exact_match(book, now):
    c = top(case2_spec(), book, now)
    assert c.sku == "SKU-001" and c.match_score >= 0.72  # the score alone said "93% match"
    assert not c.reliable  # F2.4: it was quoted 'exact'
    joined = " ".join(c.reasons)
    assert "11" in joined or "12" in joined   # stone count: about 12 in the request, 1 in the stock piece
    assert "two metals" in joined and "pave" in joined and "solitaire" in joined


def test_a_plain_request_for_the_same_stock_piece_is_still_exact(book, now):
    sp = Spec()
    for name, v in (("piece_type", "ring"), ("metal", "gold"), ("karat", 18), ("colour", "rose")):
        a = getattr(sp, name)
        a.value, a.confidence, a.source = v, 0.9, Source.TEXT
    c = StoneSpec(type="diamond", role="center", carat_each=D("0.5"))
    c.stamp(0.9, "text")
    sp.stones.value, sp.stones.confidence, sp.stones.source = [c], 0.9, Source.TEXT
    top_c = top(sp.refresh(), book, now)
    assert top_c.sku == "SKU-001" and top_c.reliable and top_c.reasons == []


def test_stone_count_alone_blocks_exact(book, now):
    c = top(case2_spec(two_tone=False, style="like this"), book, now)
    assert not c.reliable and any("stones" in r for r in c.reasons)


def test_setting_alone_blocks_exact(book, now):
    sp = case2_spec(stones_in_photo=0, two_tone=False, style="a pave ring")
    sp.stones.value = [sp.stones.value[0]]  # a single stone, rose, photo agrees
    c = top(sp.refresh(), book, now)
    assert not c.reliable and any("pave" in r and "solitaire" in r for r in c.reasons)


def test_two_metals_alone_blocks_exact(book, now):
    sp = case2_spec(stones_in_photo=0, style="like this")
    sp.stones.value = [sp.stones.value[0]]
    c = top(sp.refresh(), book, now)
    assert not c.reliable and any("two metals" in r for r in c.reasons)


def test_a_difference_of_one_stone_is_tolerated_pairs_of_earrings_for_example():
    from app.pricing.types import PriceBookRow, RowType, StoneRef
    stock = PriceBookRow(id="pb_x", row_type=RowType.STOCK_PIECE, sku="X", piece_type="earrings", karat=18, colour="rose",
                         weight_g=D("3"), stones=[StoneRef(stone_rate_id="pb_st_dia", count=2, carat_each=D("0.15"))])
    sp = Spec()
    sp.stones.value = [StoneSpec(type="diamond", role="center", count=1)]
    assert structure_differences(sp, stock) == []


def test_the_quote_is_a_range_with_a_flag_not_an_exact_price_end_to_end(ctx, db, tmp_path):
    p = tmp_path / "halo.png"
    p.write_bytes(png(ring_image(YELLOW, stones=8)))
    st = start_case(ctx, "18K yellow gold ring size 12 with a 0.5 carat diamond centre stone", image_path=str(p))
    row = db.get(QuoteRow, st.quote_id)
    assert row.kind == "range"  # the photo shows ~8 more stones than the stock solitaire
    assert not st.top_reliable and st.top_sku is not None


def test_the_jeweller_sees_why_each_stock_piece_is_not_exact(ctx, db, tmp_path):
    from app.api.views import quote_detail
    p = tmp_path / "halo.png"
    p.write_bytes(png(ring_image(YELLOW, stones=8)))
    st = start_case(ctx, "18K rose gold ring size 12 with a 0.5 carat diamond centre stone", image_path=str(p))
    d = quote_detail(ctx, db.get(QuoteRow, st.quote_id))
    m = next(x for x in d["matches"] if x["sku"] == "SKU-001")
    assert not m["reliable"] and m["reasons"] and any("stones" in r for r in m["reasons"])
