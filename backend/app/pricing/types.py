"""Typed inputs and outputs of the pricing engine. Money is always Decimal."""
from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from enum import Enum

from pydantic import BaseModel, Field

KARATS = (24, 22, 21, 18, 14, 9)


class RowType(str, Enum):
    STOCK_PIECE = "stock_piece"
    MAKING_RULE = "making_rule"
    STONE_RATE = "stone_rate"
    WEIGHT_BAND = "weight_band"


class MakingType(str, Enum):
    PER_GRAM = "per_gram"
    PERCENT = "percent"
    FLAT = "flat"


class StoneUnit(str, Enum):
    PER_CARAT = "per_carat"
    PER_PIECE = "per_piece"


class StoneRef(BaseModel):
    """A stone set in a stock piece; points at a stone_rate row."""

    stone_rate_id: str
    count: int = 1
    carat_each: Decimal | None = None


class PriceBookRow(BaseModel):
    id: str
    row_type: RowType
    active: bool = True
    effective_from: date | None = None
    effective_to: date | None = None
    sku: str | None = None
    name_en: str | None = None
    name_ar: str | None = None
    piece_type: str | None = None
    metal: str | None = "gold"
    karat: int | None = None
    colour: str | None = None
    weight_g: Decimal | None = None
    weight_min_g: Decimal | None = None
    weight_max_g: Decimal | None = None
    size_class: str | None = None
    stones: list[StoneRef] = Field(default_factory=list)
    attrs: dict = Field(default_factory=dict)  # stock matching attributes: setting, style, centre shape...
    stock_qty: int | None = None
    image_path: str | None = None
    making_type: MakingType | None = None
    making_value: Decimal | None = None
    making_min_aed: Decimal | None = None
    stone_type: str | None = None
    stone_quality: str | None = None
    stone_unit: StoneUnit | None = None
    stone_price_aed: Decimal | None = None
    making_rule_id: str | None = None
    making_override_aed: Decimal | None = None
    updated_at: datetime | None = None
    updated_by: str | None = None

    def is_current(self, on: date) -> bool:
        if not self.active:
            return False
        if self.effective_from and on < self.effective_from:
            return False
        if self.effective_to and on > self.effective_to:
            return False
        return True


class GoldRateRow(BaseModel):
    id: str
    karat: int
    rate_aed_per_g: Decimal
    source: str = "manual"
    entered_by: str | None = None
    effective_at: datetime
    created_at: datetime | None = None
    note: str | None = None


class StoneRequest(BaseModel):
    role: str = "center"  # center | side: only a missing CENTRE carat blocks pricing; a side stone without one is left out
    type: str
    quality: str | None = None
    count: int = 1
    carat_each: Decimal | None = None


class PriceRequest(BaseModel):
    """What to price. With ``sku`` it is a stock piece; otherwise a custom piece."""

    sku: str | None = None
    karat: int | None = None  # custom pieces; stock pieces take the karat from the row
    piece_type: str | None = None
    size_class: str = "medium"
    stones: list[StoneRequest] = Field(default_factory=list)
    # Jeweller-confirmed weight turns a custom range into an exact price.
    confirmed_weight_g: Decimal | None = None
    # Jeweller override of the making charge (AED flat); recorded as such on the line.
    making_override_aed: Decimal | None = None


class LineCode(str, Enum):
    METAL = "metal"
    MAKING = "making"
    STONE = "stone"
    VAT = "vat"


class PriceLine(BaseModel):
    code: LineCode
    label: str
    low: Decimal
    high: Decimal
    formula: str
    # Ids of every row the number came from (price_book / gold_rate_log / config key).
    source_ids: list[str]

    @property
    def is_exact(self) -> bool:
        return self.low == self.high


class QuoteKind(str, Enum):
    EXACT = "exact"
    RANGE = "range"


class Quote(BaseModel):
    kind: QuoteKind
    currency: str = "AED"
    sku: str | None = None
    karat: int
    weight_low_g: Decimal
    weight_high_g: Decimal
    gold_rate_id: str
    gold_rate_aed_per_g: Decimal
    gold_rate_as_of: datetime
    vat_rate: Decimal
    lines: list[PriceLine]
    subtotal_low: Decimal
    subtotal_high: Decimal
    total_low: Decimal
    total_high: Decimal
    assumptions: list[str] = Field(default_factory=list)


class PricingError(Exception):
    """Base class: the engine refuses rather than guessing."""


class MissingRateError(PricingError):
    pass


class StaleRateError(PricingError):
    pass


class MissingPriceBookRowError(PricingError):
    pass


class MissingInputError(PricingError):
    """A required input is absent (e.g. stone carat); the planner should ask the customer."""
