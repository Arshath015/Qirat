"""The structured spec. Every field is {value, confidence, source}; absent means value=None, confidence=0.

Confidence is computed by code (literal in the text vs inferred vs seen in a photo), never self-reported by the LLM.
"""
from __future__ import annotations

from decimal import Decimal
from enum import Enum
from typing import Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")

PIECE_TYPES = ("ring", "necklace", "bracelet", "earrings", "pendant", "bangle", "other")
METALS = ("gold", "platinum", "silver")
COLOURS = ("yellow", "white", "rose")
KARATS = (24, 22, 21, 18, 14, 9)
CARAT_PLAUSIBLE_MAX = 15  # a single stone above this is almost certainly a typo
STONE_COUNT_PLAUSIBLE_MAX = 200
RING_SIZE_RANGE = (3, 70)  # US 3-16, UK, EU 44-70 all appear in the UAE
LENGTH_CM_RANGE = (8, 120)

CONF_STATED = 0.9  # literally in the customer's words
CONF_ANSWER = 1.0  # the customer answered a direct question
CONF_INFERRED = 0.65  # LLM inferred from context
CONF_PHOTO = 0.6  # read from the photo
HEDGE_CAP = 0.5  # a value stated with a hedge ("18 I think?") never rises above this, whatever was parsed: below every ask threshold
KARAT_ASK_BELOW = 0.75  # karat drives the price: never accept a guess, ask unless it was stated or confirmed


class PhotoReading(BaseModel):
    """What classical CV could read from the customer's photo (see app.spec.photo)."""

    available: bool = False
    metal_colour: str | None = None
    colour_confidence: float = 0.0
    visible_stones: int | None = None
    warnings: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class Source(str, Enum):
    PHOTO = "photo"
    TEXT = "text"
    CUSTOMER_ANSWER = "customer_answer"
    JEWELLER_EDIT = "jeweller_edit"
    DEFAULT = "default"


class Attr(BaseModel, Generic[T]):
    value: T | None = None
    confidence: float = 0.0
    source: Source | None = None
    hedged: bool = False  # the customer said it with a hedge; it must be confirmed, not trusted

    @property
    def present(self) -> bool:
        return self.value is not None


class StoneSpec(BaseModel):
    type: str
    count: int = 1
    carat_each: Decimal | None = None
    quality: str | None = None
    shape: str | None = None
    setting: str | None = None
    role: str = "center"  # center | side


class SizeSpec(BaseModel):
    kind: str  # ring_size_ae | length_cm | diameter_mm
    number: Decimal


FIELDS = ("piece_type", "metal", "karat", "colour", "stones", "size", "style_notes", "engraving", "budget_aed",
          "centre_stone_change")


class Spec(BaseModel):
    spec_id: str | None = None
    request_id: str | None = None
    version: int = 1
    language: str = "en"
    piece_type: Attr[str] = Field(default_factory=Attr)
    metal: Attr[str] = Field(default_factory=Attr)
    karat: Attr[int] = Field(default_factory=Attr)
    colour: Attr[str] = Field(default_factory=Attr)
    stones: Attr[list[StoneSpec]] = Field(default_factory=Attr)
    size: Attr[SizeSpec] = Field(default_factory=Attr)
    style_notes: Attr[str] = Field(default_factory=Attr)
    engraving: Attr[str] = Field(default_factory=Attr)
    budget_aed: Attr[Decimal] = Field(default_factory=Attr)  # customer-supplied, not agent-generated
    centre_stone_change: Attr[str] = Field(default_factory=Attr)  # "smaller" | "larger" relative to the reference
    reference_images: list[str] = Field(default_factory=list)
    photo: PhotoReading | None = None
    flags: list[str] = Field(default_factory=list)
    overall_confidence: float = 0.0

    def refresh(self, ask_below: float = 0.6, flag_below: float = 0.75) -> "Spec":
        """Recompute flags and overall confidence from the field confidences."""
        flags: list[str] = []
        for name in ("piece_type", "karat", "colour", "stones", "size"):
            a: Attr = getattr(self, name)
            if not a.present:
                if name == "size" and self.piece_type.value not in ("ring", "bracelet", "bangle", "necklace"):
                    continue
                if name == "stones":
                    continue  # no stones is a valid answer; absence is not a gap
                flags.append(f"missing:{name}")
            elif a.confidence < flag_below:
                flags.append(f"low_confidence:{name}")
        for name in FIELDS:
            a = getattr(self, name)
            if getattr(a, "present", False) and a.hedged:
                flags.append(f"unconfirmed:{name}")
        flags += self._implausible()
        if self.photo and self.photo.available:
            if self.photo.visible_stones and not self.stones.present:
                flags.append("photo:stones_visible")  # the photo shows stones the customer did not mention
            if self.photo.warnings:
                flags.append("photo:low_quality")
        self.flags = flags
        # Weakest present core field; 0 if the piece type or karat is still unknown.
        present = [getattr(self, n).confidence for n in ("piece_type", "karat", "colour", "stones", "size")
                   if getattr(self, n).present]
        core_known = self.piece_type.present and self.karat.present
        self.overall_confidence = round(min(present), 2) if present and core_known else 0.0
        return self

    def _implausible(self) -> list[str]:
        """Deterministic sanity checks (ported idea from SpecVision's plausibility rules). Flags only: a human decides."""
        out: list[str] = []
        for st in self.stones.value or []:
            if st.carat_each is not None and (st.carat_each <= 0 or st.carat_each > CARAT_PLAUSIBLE_MAX):
                out.append("implausible:stone_carat")
            if st.count > STONE_COUNT_PLAUSIBLE_MAX:
                out.append("implausible:stone_count")
        if self.size.present:
            n, kind = self.size.value.number, self.size.value.kind
            lo, hi = RING_SIZE_RANGE if kind == "ring_size_ae" else LENGTH_CM_RANGE
            if not (lo <= n <= hi):
                out.append("implausible:size")
        if self.metal.present and self.metal.value != "gold":
            out.append(f"unsupported_metal:{self.metal.value}")  # automatic pricing covers gold only
        return sorted(set(out))

    def is_missing(self, field: str) -> bool:
        """True when there is no value at all for a question field (a hedged value is present, not missing)."""
        if field == "stone_carat":
            c = next((x for x in self.stones.value or [] if x.role == "center"), None)
            return c is None or c.carat_each is None
        if field == "stone_type":
            return not any(x.role == "center" for x in self.stones.value or [])
        return not getattr(self, field).present

    def needs_question(self, ask_below: float = 0.6) -> list[str]:
        """Required fields that are absent or below the ask threshold."""
        out = []
        for name in ("piece_type", "karat", "size", "colour"):
            a: Attr = getattr(self, name)
            if name in ("karat", "colour") and self.metal.present and self.metal.value != "gold":
                continue  # karat and gold colour do not apply to platinum or silver
            if name == "size" and self.piece_type.value not in ("ring", "bracelet", "bangle", "necklace"):
                continue
            floor = max(ask_below, KARAT_ASK_BELOW) if name == "karat" else ask_below
            if not a.present or a.confidence < floor:
                out.append(name)
        # "make the centre stone smaller" implies a centre stone: we need to know which one before we can size or price it.
        if self.centre_stone_change.present and not (self.stones.present and any(x.role == "center" for x in self.stones.value)):
            out.append("stone_type")
        # A hedged stone detail ("maybe half a carat?") is asked again as a confirmation.
        centre = next((x for x in self.stones.value or [] if x.role == "center"), None)
        if self.stones.present and self.stones.hedged and centre is not None:
            out.append("stone_carat" if centre.carat_each is not None else "stone_type")
        # A stone without a carat weight cannot be priced per carat (pearls are priced per piece).
        if self.stones.present and any(x.carat_each is None and x.type != "pearl" for x in self.stones.value
                                       if x.role == "center"):
            out.append("stone_carat")
        return out
