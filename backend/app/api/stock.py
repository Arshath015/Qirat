"""Jeweller stock catalogue: list, add, edit, remove and photo upload for the stock pieces the assistant offers customers.

    GET    /api/jeweller/stock            every active piece (photo, SKU, name, spec, units, price today) and totals
    GET    /api/jeweller/stock/options    the choices the form offers (piece types, karats, colours, stones, making rules)
    POST   /api/jeweller/stock            add a piece
    PUT    /api/jeweller/stock/{sku}      change a piece (only the fields sent)
    DELETE /api/jeweller/stock/{sku}      remove a piece from the catalogue (kept in the database as inactive, so old quotes
                                          that mention it still read correctly; the assistant stops offering it)
    POST   /api/jeweller/stock/{sku}/image  replace the photo (any JPEG/PNG/WebP; stored as a JPEG)

A piece's price is never typed in: it is computed by the pricing engine from its weight, karat, stones and making rule at today's
gold rate (VAT included), the same figure a customer is quoted. Units (``stock_qty``) of 0 keep a piece listed as "sold out" but
the matcher no longer offers it.
"""
from __future__ import annotations

import io
import re
from decimal import Decimal, InvalidOperation

from fastapi import APIRouter, File, HTTPException, UploadFile
from pydantic import BaseModel, Field
from PIL import Image, UnidentifiedImageError

from app.api import catalog
from app.db.models import PriceBook
from app.pricing import engine
from app.pricing.repo import load_gold_rates, load_price_book, save_price_book_row
from app.pricing.types import KARATS, PriceBookRow, PriceRequest, RowType, StoneRef
from app.seed_catalog import CATALOG_DIR

from .deps import CtxDep, Jeweller, JewellerDep

router = APIRouter()
PIECE_TYPES = ("ring", "necklace", "pendant", "bracelet", "bangle", "earrings")
COLOURS = ("yellow", "white", "rose")
MAX_IMAGE_BYTES = 8 * 1024 * 1024
_SKU = re.compile(r"^SKU-[A-Za-z0-9-]{1,20}$")


class StoneIn(BaseModel):
    stone_rate_id: str
    count: int = Field(1, ge=1, le=500)
    carat_each: Decimal | None = Field(None, gt=0, le=50)


class StockIn(BaseModel):
    sku: str | None = None
    name_en: str = Field(..., min_length=2, max_length=120)
    name_ar: str | None = Field(None, max_length=120)
    piece_type: str
    karat: int
    colour: str
    weight_g: Decimal = Field(..., gt=0, le=2000)
    stones: list[StoneIn] = []
    qty: int = Field(1, ge=0, le=9999)
    making_rule_id: str | None = None


class StockPatch(BaseModel):
    name_en: str | None = Field(None, min_length=2, max_length=120)
    name_ar: str | None = Field(None, max_length=120)
    piece_type: str | None = None
    karat: int | None = None
    colour: str | None = None
    weight_g: Decimal | None = Field(None, gt=0, le=2000)
    stones: list[StoneIn] | None = None
    qty: int | None = Field(None, ge=0, le=9999)
    making_rule_id: str | None = None


def _rows(ctx) -> list[PriceBookRow]:
    return load_price_book(ctx.session)


def _stock(rows: list[PriceBookRow]) -> list[PriceBookRow]:
    return [r for r in rows if r.row_type is RowType.STOCK_PIECE]


def _find(rows: list[PriceBookRow], sku: str, *, active_only: bool = True) -> PriceBookRow:
    for r in _stock(rows):
        if r.sku == sku and (r.active or not active_only):
            return r
    raise HTTPException(404, "Unknown stock piece.")


def _stone_label(rate: PriceBookRow | None) -> str:
    if rate is None:
        return "stone"
    return f"{rate.stone_type} {rate.stone_quality}" if rate.stone_quality else (rate.stone_type or "stone")


def _view(ctx, p: PriceBookRow, rows: list[PriceBookRow], rates) -> dict:
    by_id = {r.id: r for r in rows}
    stones = []
    for s in p.stones:
        rate = by_id.get(s.stone_rate_id)
        stones.append({"stone_rate_id": s.stone_rate_id, "type": rate.stone_type if rate else None, "label": _stone_label(rate),
                       "count": s.count, "carat_each": str(s.carat_each) if s.carat_each is not None else None})
    price = None
    try:
        q = engine.price(PriceRequest(sku=p.sku), rows, rates, ctx.now(), vat_rate=ctx.settings.vat_rate,
                         currency=ctx.settings.currency)
        price = str(q.total_low)
    except Exception:  # no current rate or a missing rule: the list still shows the piece, the price says "unavailable"
        price = None
    rule = by_id.get(p.making_rule_id) if p.making_rule_id else None
    return {"sku": p.sku, "name_en": p.name_en, "name_ar": p.name_ar, "piece_type": p.piece_type, "karat": p.karat,
            "colour": p.colour, "weight_g": str(p.weight_g), "stones": stones, "qty": p.stock_qty if p.stock_qty is not None else 0,
            "making_rule_id": p.making_rule_id, "making_label": rule.piece_type or "default" if rule else None,
            "price_aed": price, "image_url": catalog.catalog_url(p.image_path), "updated_at": p.updated_at.isoformat() if p.updated_at else None,
            "updated_by": p.updated_by}


@router.get("/stock")
def list_stock(ctx=CtxDep, who: Jeweller = JewellerDep):
    rows, rates = _rows(ctx), load_gold_rates(ctx.session)
    items = [_view(ctx, p, rows, rates) for p in sorted(_stock(rows), key=lambda r: r.sku or "") if p.active]
    priced = [i for i in items if i["price_aed"] is not None]
    return {"items": items, "totals": {
        "pieces": len(items), "units": sum(i["qty"] for i in items),
        "sold_out": sum(1 for i in items if i["qty"] <= 0),
        "value_aed": str(sum((Decimal(i["price_aed"]) * i["qty"] for i in priced), Decimal("0")))}}


@router.get("/stock/options")
def options(ctx=CtxDep, who: Jeweller = JewellerDep):
    rows = _rows(ctx)
    return {
        "piece_types": list(PIECE_TYPES), "karats": list(KARATS), "colours": list(COLOURS),
        "stones": [{"id": r.id, "type": r.stone_type, "quality": r.stone_quality, "label": _stone_label(r),
                    "unit": r.stone_unit.value if r.stone_unit else None}
                   for r in sorted(rows, key=lambda r: r.id) if r.row_type is RowType.STONE_RATE],
        "making_rules": [{"id": r.id, "piece_type": r.piece_type} for r in sorted(rows, key=lambda r: r.id)
                         if r.row_type is RowType.MAKING_RULE]}


def _check(rows: list[PriceBookRow], piece_type, karat, colour, stones, making_rule_id) -> None:
    if piece_type is not None and piece_type not in PIECE_TYPES:
        raise HTTPException(422, f"piece_type must be one of {', '.join(PIECE_TYPES)}.")
    if karat is not None and karat not in KARATS:
        raise HTTPException(422, f"karat must be one of {', '.join(map(str, KARATS))}.")
    if colour is not None and colour not in COLOURS:
        raise HTTPException(422, f"colour must be one of {', '.join(COLOURS)}.")
    rates = {r.id: r for r in rows if r.row_type is RowType.STONE_RATE}
    for s in stones or []:
        rate = rates.get(s.stone_rate_id)
        if rate is None:
            raise HTTPException(422, f"Unknown stone {s.stone_rate_id!r}.")
        if rate.stone_unit and rate.stone_unit.value == "per_carat" and s.carat_each is None:
            raise HTTPException(422, f"{_stone_label(rate)} is priced per carat: give the carat weight of each stone.")
    if making_rule_id is not None and not any(r.id == making_rule_id and r.row_type is RowType.MAKING_RULE for r in rows):
        raise HTTPException(422, "Unknown making rule.")


def _default_rule(rows: list[PriceBookRow], piece_type: str) -> str | None:
    rules = [r for r in rows if r.row_type is RowType.MAKING_RULE]
    specific = [r for r in rules if r.piece_type == piece_type]
    pool = specific or [r for r in rules if r.piece_type is None]
    return sorted(pool, key=lambda r: r.id)[0].id if pool else None


def _next_sku(rows: list[PriceBookRow], piece_type: str) -> str:
    series = {"ring": 1, "necklace": 2, "bracelet": 3, "bangle": 3, "earrings": 4, "pendant": 5}[piece_type] * 1000
    used = [int(m.group(1)) for r in _stock(rows) if (m := re.fullmatch(r"SKU-(\d+)", r.sku or ""))]
    nxt = max([n for n in used if series <= n < series + 1000], default=series) + 1
    return f"SKU-{nxt}"


def _stones(items: list[StoneIn]) -> list[StoneRef]:
    return [StoneRef(stone_rate_id=s.stone_rate_id, count=s.count, carat_each=s.carat_each) for s in items]


def _priceable(ctx, rows: list[PriceBookRow], row: PriceBookRow) -> None:
    """Refuse a piece the engine cannot price (so a bad entry never reaches a customer quote)."""
    candidate = [r for r in rows if r.id != row.id] + [row]
    try:
        engine.price(PriceRequest(sku=row.sku), candidate, load_gold_rates(ctx.session), ctx.now(),
                     vat_rate=ctx.settings.vat_rate, currency=ctx.settings.currency)
    except engine.MissingRateError as e:
        raise HTTPException(422, f"No gold rate for {row.karat}K yet: add it under Gold rate first. ({e})")
    except Exception as e:
        raise HTTPException(422, f"This piece cannot be priced: {e}")


@router.post("/stock", status_code=201)
def add_piece(body: StockIn, ctx=CtxDep, who: Jeweller = JewellerDep):
    rows = _rows(ctx)
    _check(rows, body.piece_type, body.karat, body.colour, body.stones, body.making_rule_id)
    sku = (body.sku or "").strip().upper() or _next_sku(rows, body.piece_type)
    if not _SKU.match(sku):
        raise HTTPException(422, "A SKU looks like SKU-1234.")
    if any(r.sku == sku for r in _stock(rows)):
        raise HTTPException(409, f"{sku} already exists.")
    n = 1 + max([int(m.group(1)) for r in rows if (m := re.fullmatch(r"pb_stk_(\d+)", r.id))] or [0])
    row = PriceBookRow(id=f"pb_stk_{n:03d}", row_type=RowType.STOCK_PIECE, sku=sku, piece_type=body.piece_type, karat=body.karat,
                       colour=body.colour, weight_g=body.weight_g, making_rule_id=body.making_rule_id or _default_rule(rows, body.piece_type),
                       name_en=body.name_en.strip(), name_ar=(body.name_ar or "").strip() or None, stones=_stones(body.stones),
                       stock_qty=body.qty, updated_at=ctx.now(), updated_by=who.name)
    _priceable(ctx, rows, row)
    save_price_book_row(ctx.session, row)
    ctx.session.flush()
    return _view(ctx, row, _rows(ctx), load_gold_rates(ctx.session))


@router.put("/stock/{sku}")
def edit_piece(sku: str, body: StockPatch, ctx=CtxDep, who: Jeweller = JewellerDep):
    rows = _rows(ctx)
    row = _find(rows, sku)
    sent = body.model_dump(exclude_unset=True)
    _check(rows, sent.get("piece_type"), sent.get("karat"), sent.get("colour"), body.stones, sent.get("making_rule_id"))
    upd = {}
    for src, dst in (("name_en", "name_en"), ("name_ar", "name_ar"), ("piece_type", "piece_type"), ("karat", "karat"),
                     ("colour", "colour"), ("weight_g", "weight_g"), ("qty", "stock_qty"), ("making_rule_id", "making_rule_id")):
        if src in sent and sent[src] is not None:
            upd[dst] = sent[src].strip() if isinstance(sent[src], str) else sent[src]
    if "name_ar" in sent:
        upd["name_ar"] = (sent["name_ar"] or "").strip() or None
    if body.stones is not None:
        upd["stones"] = _stones(body.stones)
    if "piece_type" in upd and "making_rule_id" not in upd and upd["piece_type"] != row.piece_type:
        upd["making_rule_id"] = _default_rule(rows, upd["piece_type"])  # a different kind of piece uses its own making rule
    new = row.model_copy(update={**upd, "updated_at": ctx.now(), "updated_by": who.name})
    _priceable(ctx, rows, new)
    save_price_book_row(ctx.session, new)
    ctx.session.flush()
    return _view(ctx, new, _rows(ctx), load_gold_rates(ctx.session))


@router.delete("/stock/{sku}")
def remove_piece(sku: str, ctx=CtxDep, who: Jeweller = JewellerDep):
    row = _find(_rows(ctx), sku)
    save_price_book_row(ctx.session, row.model_copy(update={"active": False, "updated_at": ctx.now(), "updated_by": who.name}))
    ctx.session.flush()
    return {"removed": sku}


@router.post("/stock/{sku}/image")
async def set_image(sku: str, image: UploadFile = File(...), ctx=CtxDep, who: Jeweller = JewellerDep):
    row = _find(_rows(ctx), sku)
    raw = await image.read(MAX_IMAGE_BYTES + 1)
    if len(raw) > MAX_IMAGE_BYTES:
        raise HTTPException(413, "The photo is larger than 8 MB.")
    try:
        im = Image.open(io.BytesIO(raw))
        im.load()
    except (UnidentifiedImageError, OSError):
        raise HTTPException(422, "That file is not a picture (use JPEG, PNG or WebP).")
    if im.mode in ("RGBA", "LA", "P"):  # flatten transparency onto white: the catalogue photos are shown on white
        im = im.convert("RGBA")
        flat = Image.new("RGB", im.size, (255, 255, 255))
        flat.paste(im, mask=im.getchannel("A"))
        im = flat
    im = im.convert("RGB")
    im.thumbnail((1200, 1200))
    folder = catalog.ROOT / CATALOG_DIR
    folder.mkdir(parents=True, exist_ok=True)
    im.save(folder / f"{row.sku}.jpg", "JPEG", quality=88, optimize=True)
    save_price_book_row(ctx.session, row.model_copy(update={"image_path": f"{CATALOG_DIR}/{row.sku}.jpg", "updated_at": ctx.now(),
                                                            "updated_by": who.name}))
    ctx.session.flush()
    return {"image_url": catalog.catalog_url(f"{CATALOG_DIR}/{row.sku}.jpg")}
