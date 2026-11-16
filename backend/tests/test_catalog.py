"""The seed catalog: 50 stock pieces, each with a real (non-placeholder) product photo."""
from pathlib import Path

import cv2
import numpy as np
import pytest

from app.seed import price_book_rows
from app.pricing.types import RowType
from tests.test_api import client  # noqa: F401  (client is a fixture)

ROOT = Path(__file__).resolve().parents[1]
STOCK = [r for r in price_book_rows() if r.row_type is RowType.STOCK_PIECE]


def test_the_catalog_has_50_distinct_pieces():
    assert len(STOCK) == 50
    assert len({r.sku for r in STOCK}) == 50 and len({r.image_path for r in STOCK}) == 50


BACKDROP = (244, 244, 242)  # BGR order differs: compared per channel below, all three are within the tolerance


@pytest.mark.parametrize("row", STOCK, ids=lambda r: r.sku)
def test_every_piece_has_a_real_normalized_photo_not_a_placeholder(row):
    p = ROOT / row.image_path
    assert p.is_file(), row.image_path
    assert p.stat().st_size > 5_000, f"{row.sku}: {p.stat().st_size} bytes looks like a placeholder"
    img = cv2.imread(str(p))
    assert img is not None and img.shape[:2] == (800, 800), f"{row.sku}: catalog photos are all 800x800"
    for y, x in ((0, 0), (0, 799), (799, 0), (799, 799), (400, 4)):  # the same plain backdrop on every photo
        assert all(abs(int(c) - b) <= 8 for c, b in zip(img[y, x][::-1], BACKDROP)), f"{row.sku}: backdrop at {(y, x)}"
    away = (abs(img.astype(int) - np.array(BACKDROP[::-1])).max(axis=2) > 25).mean()
    assert 0.004 < away < 0.6, f"{row.sku}: the piece covers {away:.1%} of the frame (empty cut-out or no background removed)"


@pytest.mark.parametrize("row", STOCK, ids=lambda r: r.sku)
def test_the_untouched_original_is_kept_in_raw(row):
    raw = ROOT / "data/fixtures/catalog/raw" / f"{row.sku}.jpg"
    assert raw.is_file() and raw.stat().st_size > 10_000
    img = cv2.imread(str(raw))
    assert img is not None and min(img.shape[:2]) >= 400
    assert raw.read_bytes() != (ROOT / row.image_path).read_bytes()  # the catalog image is a processed copy, not the raw file


def test_the_photos_are_unique_files():
    assert len({(ROOT / r.image_path).read_bytes() for r in STOCK}) == 50  # no two pieces share the same image
    assert len({(ROOT / "data/fixtures/catalog/raw" / f"{r.sku}.jpg").read_bytes() for r in STOCK}) == 50


def test_the_catalog_covers_the_axes_the_matcher_is_tested_on():
    assert {r.piece_type for r in STOCK} >= {"ring", "necklace", "bracelet", "bangle", "earrings", "pendant"}
    assert {r.karat for r in STOCK} >= {18, 21, 22, 24}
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


def test_the_specs_are_what_a_gulf_jeweller_would_stock():
    """Karat/stone/colour combinations a real Dubai shop would not carry are not in the sample stock."""
    for r in STOCK:
        assert r.karat in (18, 21, 22, 24), f"{r.sku}: {r.karat}K is not a Gulf retail karat (no 14K or 9K stock)"
        if r.karat == 24:  # pure gold is too soft to hold stones: coins, bars, plain pendants and bangles only
            assert not r.stones, f"{r.sku}: a 24K piece must not be stone-set"
        if r.colour in ("white", "rose"):  # white and rose gold are alloys made in 18K, not 21K/22K/24K
            assert r.karat == 18, f"{r.sku}: {r.colour} gold at {r.karat}K"
        if r.stones and r.piece_type in ("ring", "earrings"):
            assert r.karat in (18, 22), f"{r.sku}: stone-set {r.piece_type} in {r.karat}K"
        for s in r.stones:  # stone counts and sizes are plausible for the setting
            assert s.count >= 1 and (s.carat_each is None or s.carat_each > 0)
    assert sum(1 for r in STOCK if r.karat == 24) >= 1 and sum(1 for r in STOCK if r.karat == 21) >= 1


def test_the_catalog_photo_endpoint_serves_only_catalog_files(client):
    r = client.get("/api/catalog/SKU-1001.jpg")
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg" and r.content[:3] == b"\xff\xd8\xff"
    for bad in ("SKU-9999.jpg", "..%5Cdev.db", "SKU-1001.png", "raw%2FSKU-1001.jpg", "SOURCES.md", "x.jpg"):
        assert client.get(f"/api/catalog/{bad}").status_code == 404, bad


def test_catalog_url_only_for_files_that_exist():
    import re

    from app.api.catalog import catalog_url
    url = catalog_url("data/fixtures/catalog/SKU-1001.jpg")
    assert re.fullmatch(r"/api/catalog/SKU-1001\.jpg\?v=[0-9a-f]+-[0-9a-f]+", url)
    assert catalog_url("data" + chr(92) + "fixtures" + chr(92) + "catalog" + chr(92) + "SKU-1001.jpg") == url  # a Windows-style stored path
    assert catalog_url(None) is None and catalog_url("data/fixtures/catalog/SKU-0000.jpg") is None



def test_the_quote_detail_gives_each_match_its_photo_url(client, monkeypatch):
    import app.api.views as views
    from tests.test_api import JW, pending_quote, start
    monkeypatch.setattr(views, "catalog_url", lambda p: f"/api/catalog/{(p or 'none')}")
    start(client, "18K rose gold ring size 12")
    qid = pending_quote(client)
    d = client.get(f"/api/jeweller/quotes/{qid}", headers=JW).json()
    assert d["matches"] and all("image_url" in m for m in d["matches"])


# --------------------------------------------------------------------------- spec vs photo consistency
import hashlib  # noqa: E402
import json  # noqa: E402

from app.seed_catalog import CATALOG  # noqa: E402

CAT = ROOT / "data/fixtures/catalog"
PID = {row[0]: row[1] for row in CATALOG}
STONE_OF = {"pb_st_ruby": "ruby", "pb_st_sapphire": "sapphire", "pb_st_emerald": "emerald"}


def colour_shares(sku: str) -> dict:
    """Rough colour content of the piece in its catalog photo (the backdrop is one plain colour, so the piece is easy to isolate).
    Calibrated on the current images: if the photos are re-processed, re-check these numbers."""
    im = cv2.imread(str(CAT / f"{sku}.jpg"))
    fg = np.abs(im.astype(int) - np.array(BACKDROP[::-1])).max(axis=2) > 30
    hsv = cv2.cvtColor(im, cv2.COLOR_BGR2HSV).astype(int)
    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    n = max(int(fg.sum()), 1)
    warm = (fg & (s > 60) & (v > 50) & (((h >= 17) & (h <= 34)) | (h <= 16) | (h >= 168)) & (s < 150)).sum() / n
    return {
        "warm": warm, "white": (fg & (s < 35) & (v > 110)).sum() / n,
        "ruby": (fg & (s > 150) & (v > 60) & ((h <= 5) | (h >= 172))).sum() / n,
        "sapphire": (fg & (s > 110) & (v > 40) & (h >= 100) & (h <= 130)).sum() / n,
        "emerald": (fg & (s > 90) & (v > 40) & (h >= 40) & (h <= 90)).sum() / n,
    }


def test_the_manifest_says_which_pexels_photo_each_raw_file_is():
    """Catches the class of bug where a SKU's photo id was changed (or a file swapped) but the raw file was not re-fetched, or
    the other way round: the raw file on disk must be exactly the Pexels photo the catalog row names."""
    manifest = json.loads((CAT / "manifest.json").read_text(encoding="utf-8"))
    assert set(manifest) == set(PID)
    for sku, pid in PID.items():
        assert manifest[sku]["pexels_id"] == pid, f"{sku}: the catalog says photo {pid}, the raw file was fetched for {manifest[sku]['pexels_id']}"
        raw = (CAT / "raw" / f"{sku}.jpg").read_bytes()
        assert hashlib.sha256(raw).hexdigest() == manifest[sku]["raw_sha256"], f"{sku}: raw file changed since it was fetched"
    sources = (CAT / "SOURCES.md").read_text(encoding="utf-8")
    assert all(f"[{pid}](https://www.pexels.com/photo/{pid}/)" in sources for pid in PID.values())


# The metal of this photo is tiny or dark (a necklace on a black mannequin bust), so its colour share says nothing.
METAL_COLOUR_NOT_MEASURABLE = {"SKU-2003"}


@pytest.mark.parametrize("row", STOCK, ids=lambda r: r.sku)
def test_the_spec_is_consistent_with_what_its_own_photo_shows(row):
    c = colour_shares(row.sku)
    # metal: a white-gold piece has almost no warm metal, a yellow/rose one has a clear share of it
    if row.sku not in METAL_COLOUR_NOT_MEASURABLE:
        warm_ratio = c["warm"] / max(c["warm"] + c["white"], 1e-9)
        if row.colour == "white":
            assert warm_ratio <= 0.22, f"{row.sku}: specced white gold but the photo is {warm_ratio:.0%} warm metal"
        else:
            assert warm_ratio >= 0.17, f"{row.sku}: specced {row.colour} gold but the photo is only {warm_ratio:.0%} warm metal"
    # stones: a coloured main stone shows its colour; a piece with no such stone does not (accent stones are too small to judge)
    main = {}
    for s in row.stones:
        kind = STONE_OF.get(s.stone_rate_id)
        if kind and (s.carat_each or 0) >= 0.1:
            main[kind] = True
    pink = "pink" in (row.name_en or "").lower()
    if "ruby" in main:
        assert c["ruby"] >= 0.003, f"{row.sku}: specced with a ruby, the photo shows no red stone ({c['ruby']:.3f})"
    if "sapphire" in main and not pink:
        assert c["sapphire"] >= 0.02, f"{row.sku}: specced with a sapphire, the photo shows no blue stone ({c['sapphire']:.3f})"
    if "emerald" in main:
        assert c["emerald"] >= 0.01, f"{row.sku}: specced with an emerald, the photo shows no green stone ({c['emerald']:.3f})"
    has = {STONE_OF[s.stone_rate_id] for s in row.stones if s.stone_rate_id in STONE_OF}
    if "ruby" not in has and not pink:
        assert c["ruby"] < 0.02, f"{row.sku}: the photo shows a red stone ({c['ruby']:.3f}) but the spec has no ruby"
    if "sapphire" not in has:
        assert c["sapphire"] < 0.03, f"{row.sku}: the photo shows a blue stone ({c['sapphire']:.3f}) but the spec has no sapphire"
    if "emerald" not in has:
        assert c["emerald"] < 0.01, f"{row.sku}: the photo shows a green stone ({c['emerald']:.3f}) but the spec has no emerald"
