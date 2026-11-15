"""Deterministic, explainable stock matching. No LLM.

Ported from SpecVision AI's matching.py (weighted attribute scoring with per-attribute
explanations, stable ranking, neutral score for missing data, reliability threshold). The
attribute set changed from rings-only/USD to the jewellery spec; candidates are ``stock_piece``
rows of the price_book (so a match can be priced exactly by the pricing engine).
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Sequence

from pydantic import BaseModel

from app.pricing.types import PriceBookRow, RowType
from app.spec.schema import Spec

WEIGHTS = {"piece_type": 0.25, "stone_type": 0.20, "karat": 0.15, "colour": 0.15, "stone_carat": 0.15,
           "setting": 0.10}
assert abs(sum(WEIGHTS.values()) - 1.0) < 1e-9
NEUTRAL = 0.5  # missing data neither helps nor hurts much
CARAT_PARTIAL_REL = 0.25
CARAT_CONTRADICTION_REL = 0.6


class AttributeScore(BaseModel):
    attribute: str
    wanted: str
    stock: str
    weight: float
    score: float
    status: str  # exact_match | partial_match | contradiction | missing_data


class Candidate(BaseModel):
    sku: str
    price_book_id: str
    name_en: str | None
    name_ar: str | None
    image_path: str | None
    match_score: float
    reliable: bool
    explanations: list[AttributeScore]


class MatchResult(BaseModel):
    candidates: list[Candidate]
    reliable_match_found: bool
    threshold: float


def _cat(wanted, have) -> tuple[float, str]:
    if wanted is None or have is None:
        return NEUTRAL, "missing_data"
    return (1.0, "exact_match") if wanted == have else (0.0, "contradiction")


def _carat(wanted: Decimal | None, have: Decimal | None) -> tuple[float, str]:
    if wanted is None or have is None:
        return NEUTRAL, "missing_data"
    if wanted == have:
        return 1.0, "exact_match"
    rel = float(abs(wanted - have) / max(have, Decimal("0.1")))
    if rel <= CARAT_PARTIAL_REL:
        return 0.75, "partial_match"
    if rel <= CARAT_CONTRADICTION_REL:
        return 0.35, "partial_match"
    return 0.0, "contradiction"


def _stock_stone(piece: PriceBookRow, by_id: dict[str, PriceBookRow]) -> tuple[str | None, Decimal | None]:
    """Type and carat of the piece's main (first) stone, via its stone_rate reference."""
    if not piece.stones:
        return None, None
    ref = piece.stones[0]
    rate = by_id.get(ref.stone_rate_id)
    return (rate.stone_type if rate else None), ref.carat_each


def match(spec: Spec, price_book: Sequence[PriceBookRow], *, on: date, threshold: float = 0.72,
          top_n: int = 3) -> MatchResult:
    book = [r for r in price_book if r.is_current(on)]
    by_id = {r.id: r for r in book}
    want_stone = next((s for s in (spec.stones.value or []) if s.role == "center"), None)
    style = (spec.style_notes.value or "").lower() if spec.style_notes.present else ""
    scored: list[Candidate] = []

    for p in book:
        if p.row_type is not RowType.STOCK_PIECE or (p.stock_qty is not None and p.stock_qty <= 0):
            continue
        s_type, s_carat = _stock_stone(p, by_id)
        parts: list[tuple[str, str, str, float, str]] = []

        sc, st = _cat(spec.piece_type.value, p.piece_type)
        parts.append(("piece_type", str(spec.piece_type.value), str(p.piece_type), sc, st))

        if want_stone is None:
            if s_type is None:
                sc, st = 1.0, "exact_match"  # neither the request nor the stock piece has a stone
            else:
                sc, st = 0.3, "partial_match"  # the stock piece has a stone the customer did not ask for
        else:
            sc, st = _cat(want_stone.type, s_type)
        parts.append(("stone_type", str(want_stone.type if want_stone else None), str(s_type), sc, st))

        # A different karat is a partial match (the jeweller can make it in the wanted karat).
        if spec.karat.value is None or p.karat is None:
            sc, st = NEUTRAL, "missing_data"
        elif spec.karat.value == p.karat:
            sc, st = 1.0, "exact_match"
        else:
            sc, st = 0.4, "partial_match"
        parts.append(("karat", str(spec.karat.value), str(p.karat), sc, st))

        sc, st = _cat(spec.colour.value, p.colour)
        parts.append(("colour", str(spec.colour.value), str(p.colour), sc, st))

        if want_stone is None and s_type is None:
            sc, st = 1.0, "exact_match"
        else:
            sc, st = _carat(want_stone.carat_each if want_stone else None, s_carat)
        parts.append(("stone_carat", str(want_stone.carat_each if want_stone else None), str(s_carat), sc, st))

        setting = p.attrs.get("setting")
        if not style or setting is None:
            sc, st = NEUTRAL, "missing_data"
        else:
            sc, st = (1.0, "exact_match") if str(setting).lower() in style else (0.3, "partial_match")
        parts.append(("setting", style[:30] or "None", str(setting), sc, st))

        total = sum(WEIGHTS[a] * sc for a, _w, _h, sc, _st in parts)
        # A stock piece is only auto-quoted at an exact price when the things that define the piece all match:
        # piece type, karat, colour, stone type and stone weight. Missing information is never enough to claim "the same piece".
        status = {a: st for a, _w, _h, _sc, st in parts}
        defining = all(status[a] == "exact_match" for a in ("piece_type", "karat", "colour", "stone_type", "stone_carat"))
        scored.append(Candidate(
            sku=p.sku or p.id, price_book_id=p.id, name_en=p.name_en, name_ar=p.name_ar, image_path=p.image_path,
            match_score=round(total, 4), reliable=total >= threshold and defining,
            explanations=[AttributeScore(attribute=a, wanted=w, stock=h, weight=WEIGHTS[a], score=round(sc, 3),
                                         status=st) for a, w, h, sc, st in parts]))

    scored.sort(key=lambda c: (-c.match_score, c.sku))
    top = scored[:top_n]
    return MatchResult(candidates=top, reliable_match_found=bool(top and top[0].reliable), threshold=threshold)
