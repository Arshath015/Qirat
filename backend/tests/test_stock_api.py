"""The jeweller's stock catalogue: list, add, edit, remove, photo; and that the assistant follows the catalogue."""
import io
import shutil

import pytest
from PIL import Image

import app.api.catalog as catalog
from app.seed_catalog import CATALOG_DIR
from tests.test_api import JW, client  # noqa: F401  (client is a fixture)


@pytest.fixture
def photos(tmp_path, monkeypatch):
    root = tmp_path / "backend"
    (root / CATALOG_DIR).mkdir(parents=True)
    shutil.copy(catalog.ROOT / CATALOG_DIR / "SKU-1001.jpg", root / CATALOG_DIR / "SKU-1001.jpg")
    monkeypatch.setattr(catalog, "ROOT", root)
    return root / CATALOG_DIR


NEW = {"name_en": "Rose gold test ring", "piece_type": "ring", "karat": 18, "colour": "rose", "weight_g": "4.5", "qty": 3,
       "stones": [{"stone_rate_id": "pb_st_dia", "count": 1, "carat_each": "0.30"}]}


def png_bytes(size=(300, 200), colour=(200, 30, 60, 128)):
    b = io.BytesIO()
    Image.new("RGBA", size, colour).save(b, "PNG")
    return b.getvalue()


def test_the_stock_list_has_every_piece_with_photo_units_and_a_computed_price(client):
    r = client.get("/api/jeweller/stock", headers=JW).json()
    assert r["totals"]["pieces"] == 50 and r["totals"]["units"] == 50
    first = r["items"][0]
    assert first["sku"] == "SKU-1001" and first["name_en"] == "Rose gold solitaire ring" and first["qty"] == 1
    assert first["image_url"].startswith("/api/catalog/SKU-1001.jpg?v=")
    assert first["stones"][0]["type"] == "diamond" and first["price_aed"]  # priced by the engine, VAT in


def test_the_stock_list_price_is_the_same_figure_a_customer_is_quoted(client):
    from app.pricing import engine
    from app.pricing.repo import load_gold_rates, load_price_book
    from app.pricing.types import PriceRequest
    from app.db.base import make_session_factory
    from tests.test_api import NOW
    with make_session_factory(client.app.state.engine).begin() as s:
        q = engine.price(PriceRequest(sku="SKU-1005"), load_price_book(s), load_gold_rates(s), NOW)
    row = next(i for i in client.get("/api/jeweller/stock", headers=JW).json()["items"] if i["sku"] == "SKU-1005")
    assert row["price_aed"] == str(q.total_low)


def test_it_needs_the_jeweller_token(client):
    assert client.get("/api/jeweller/stock").status_code == 401
    assert client.post("/api/jeweller/stock", json=NEW).status_code == 401
    assert client.delete("/api/jeweller/stock/SKU-1001").status_code == 401


def test_options_list_what_the_form_offers(client):
    o = client.get("/api/jeweller/stock/options", headers=JW).json()
    assert "ring" in o["piece_types"] and 18 in o["karats"] and set(o["colours"]) == {"yellow", "white", "rose"}
    assert any(s["id"] == "pb_st_dia" for s in o["stones"]) and any(m["id"] == "pb_mk_ring" for m in o["making_rules"])


def test_add_a_piece_gets_the_next_sku_its_own_making_rule_and_a_price(client):
    r = client.post("/api/jeweller/stock", json=NEW, headers=JW)
    assert r.status_code == 201, r.text
    p = r.json()
    assert p["sku"] == "SKU-1023" and p["qty"] == 3 and p["making_rule_id"] == "pb_mk_ring" and p["price_aed"]
    assert p["image_url"] is None
    assert client.get("/api/jeweller/stock", headers=JW).json()["totals"]["pieces"] == 51
    second = client.post("/api/jeweller/stock", json=NEW, headers=JW).json()
    assert second["sku"] == "SKU-1024"  # never reuses a SKU


def test_add_refuses_bad_input_with_a_clear_message(client):
    bad = lambda **k: client.post("/api/jeweller/stock", json={**NEW, **k}, headers=JW)  # noqa: E731
    assert bad(karat=19).status_code == 422
    assert bad(colour="green").status_code == 422
    assert bad(piece_type="crown").status_code == 422
    assert bad(weight_g="0").status_code == 422
    assert bad(name_en="").status_code == 422
    assert bad(sku="1234").status_code == 422
    assert bad(sku="SKU-1001").status_code == 409
    r = bad(stones=[{"stone_rate_id": "pb_st_dia", "count": 1}])  # a per-carat stone needs its carat
    assert r.status_code == 422 and "carat" in r.json()["detail"]
    assert bad(stones=[{"stone_rate_id": "nope", "count": 1, "carat_each": "0.2"}]).status_code == 422


def test_edit_changes_only_the_fields_sent_and_the_price_follows(client):
    before = next(i for i in client.get("/api/jeweller/stock", headers=JW).json()["items"] if i["sku"] == "SKU-1001")
    r = client.put("/api/jeweller/stock/SKU-1001", json={"qty": 7, "weight_g": "6.000"}, headers=JW)
    assert r.status_code == 200, r.text
    p = r.json()
    assert p["qty"] == 7 and p["weight_g"] == "6.000" and p["name_en"] == before["name_en"] and p["karat"] == 18
    assert float(p["price_aed"]) > float(before["price_aed"])  # heavier: dearer
    assert p["updated_by"] == "Salim"
    assert client.put("/api/jeweller/stock/SKU-9999", json={"qty": 1}, headers=JW).status_code == 404
    assert client.put("/api/jeweller/stock/SKU-1001", json={"karat": 5}, headers=JW).status_code == 422


def test_changing_the_piece_type_switches_to_that_types_making_rule(client):
    p = client.put("/api/jeweller/stock/SKU-1001", json={"piece_type": "pendant"}, headers=JW).json()
    assert p["making_rule_id"] == "pb_mk_pendant"


def test_remove_takes_the_piece_off_the_list_and_the_assistant_stops_offering_it(client):
    assert client.delete("/api/jeweller/stock/SKU-1001", headers=JW).json() == {"removed": "SKU-1001"}
    items = client.get("/api/jeweller/stock", headers=JW).json()["items"]
    assert "SKU-1001" not in [i["sku"] for i in items]
    assert client.delete("/api/jeweller/stock/SKU-1001", headers=JW).status_code == 404
    from app.db.base import make_session_factory
    from app.pricing.repo import load_price_book
    from app.pricing.types import RowType
    with make_session_factory(client.app.state.engine).begin() as s:
        row = next(r for r in load_price_book(s) if r.sku == "SKU-1001")
        assert row.active is False  # kept for old quotes, not offered any more
    again = client.post("/api/jeweller/stock", json={**NEW, "sku": "SKU-1001"}, headers=JW)
    assert again.status_code == 409  # a removed SKU is not silently reused


def test_zero_units_keep_the_piece_listed_but_the_matcher_skips_it(client):
    client.put("/api/jeweller/stock/SKU-1001", json={"qty": 0}, headers=JW)
    t = client.get("/api/jeweller/stock", headers=JW).json()
    assert t["totals"]["sold_out"] == 1 and "SKU-1001" in [i["sku"] for i in t["items"]]
    from app.db.base import make_session_factory
    from app.inventory.match import match
    from app.pricing.repo import load_price_book
    from app.spec.schema import Spec
    from tests.test_api import NOW
    with make_session_factory(client.app.state.engine).begin() as s:
        res = match(Spec(), load_price_book(s), on=NOW.date())
        assert "SKU-1001" not in [c.sku for c in res.candidates]


def test_a_photo_is_stored_as_a_jpeg_flattened_on_white_with_a_new_versioned_url(client, photos):
    p = client.post("/api/jeweller/stock", json=NEW, headers=JW).json()
    r = client.post(f"/api/jeweller/stock/{p['sku']}/image", files={"image": ("x.png", png_bytes(), "image/png")}, headers=JW)
    assert r.status_code == 200, r.text
    url = r.json()["image_url"]
    assert url.startswith(f"/api/catalog/{p['sku']}.jpg?v=")
    got = client.get(url)
    assert got.status_code == 200 and got.headers["content-type"] == "image/jpeg"
    im = Image.open(io.BytesIO(got.content))
    assert im.format == "JPEG" and im.size == (300, 200)
    assert next(i for i in client.get("/api/jeweller/stock", headers=JW).json()["items"] if i["sku"] == p["sku"])["image_url"] == url


def test_a_non_picture_or_oversized_upload_is_refused(client, photos):
    r = client.post("/api/jeweller/stock/SKU-1001/image", files={"image": ("x.txt", b"hello", "text/plain")}, headers=JW)
    assert r.status_code == 422
    big = client.post("/api/jeweller/stock/SKU-1001/image", files={"image": ("x.png", b"0" * (8 * 1024 * 1024 + 5), "image/png")}, headers=JW)
    assert big.status_code == 413
    assert client.post("/api/jeweller/stock/SKU-9999/image", files={"image": ("x.png", png_bytes(), "image/png")}, headers=JW).status_code == 404


def test_a_piece_in_a_karat_with_no_gold_rate_is_refused_with_advice(client):
    from sqlalchemy import delete
    from app.db.base import make_session_factory
    from app.db.models import GoldRateLog
    with make_session_factory(client.app.state.engine).begin() as s:
        s.execute(delete(GoldRateLog).where(GoldRateLog.karat == 14))
    r = client.post("/api/jeweller/stock", json={**NEW, "karat": 14}, headers=JW)
    assert r.status_code == 422 and "gold rate" in r.json()["detail"]
