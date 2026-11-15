"""The seed catalog: 50 stock pieces, each with a real (non-placeholder) product photo."""
from pathlib import Path

import cv2
import pytest

from app.seed import price_book_rows
from app.pricing.types import RowType

ROOT = Path(__file__).resolve().parents[1]
STOCK = [r for r in price_book_rows() if r.row_type is RowType.STOCK_PIECE]


def test_the_catalog_has_50_distinct_pieces():
    assert len(STOCK) == 50
    assert len({r.sku for r in STOCK}) == 50 and len({r.image_path for r in STOCK}) == 50


@pytest.mark.parametrize("row", STOCK, ids=lambda r: r.sku)
def test_every_piece_has_a_real_photo_not_a_placeholder(row):
    p = ROOT / row.image_path
    assert p.is_file(), row.image_path
    assert p.stat().st_size > 10_000, f"{row.sku}: {p.stat().st_size} bytes looks like a placeholder"
    img = cv2.imread(str(p))
    assert img is not None and min(img.shape[:2]) >= 400, f"{row.sku}: not a decodable photo of useful size"
    assert float(img.std()) > 8, f"{row.sku}: almost no detail (a flat placeholder?)"


def test_the_photos_are_unique_files():
    sizes = {(ROOT / r.image_path).read_bytes() for r in STOCK}
    assert len(sizes) == 50  # no two pieces share the same image


def test_the_catalog_covers_the_axes_the_matcher_is_tested_on():
    assert {r.piece_type for r in STOCK} >= {"ring", "necklace", "bracelet", "bangle", "earrings", "pendant"}
    assert {r.karat for r in STOCK} >= {14, 18, 21, 22, 24}
    assert {r.colour for r in STOCK} == {"yellow", "rose", "white"}
    refs = {s.stone_rate_id for r in STOCK for s in r.stones}
    assert {"pb_st_dia", "pb_st_ruby", "pb_st_emerald", "pb_st_sapphire"} <= refs
    assert any(not r.stones for r in STOCK)  # plain pieces too


def test_sources_file_records_the_license_and_every_photo():
    text = (ROOT / "data/fixtures/catalog/SOURCES.md").read_text(encoding="utf-8")
    assert "Pexels License" in text and all(r.sku in text for r in STOCK)


def test_the_seed_writes_all_50_with_their_image_paths():
    from datetime import datetime

    from app.db import models  # noqa: F401
    from app.db.base import Base, make_engine, make_session_factory
    from app.db.models import PriceBook
    from app.seed import seed
    engine = make_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with make_session_factory(engine)() as s:
        seed(s, datetime(2026, 1, 1))
        rows = s.query(PriceBook).filter(PriceBook.row_type == "stock_piece").all()
        assert len(rows) == 50 and all(r.image_path and r.image_path.startswith("data/fixtures/catalog/") for r in rows)
