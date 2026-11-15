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

CONF_STATED = 0.9  # literally in the customer's words
CONF_ANSWER = 1.0  # the customer answered a direct question
CONF_INFERRED = 0.65  # LLM inferred from context
CONF_PHOTO = 0.6  # read from the photo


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


FIELDS = ("piece_type", "metal", "karat", "colour", "stones", "size", "style_notes", "engraving", "budget_aed")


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
    reference_images: list[str] = Field(default_factory=list)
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
        self.flags = flags
        # Weakest present core field; 0 if the piece type or karat is still unknown.
        present = [getattr(self, n).confidence for n in ("piece_type", "karat", "colour", "stones", "size")
                   if getattr(self, n).present]
        core_known = self.piece_type.present and self.karat.present
        self.overall_confidence = round(min(present), 2) if present and core_known else 0.0
        return self

    def needs_question(self, ask_below: float = 0.6) -> list[str]:
        """Required fields that are absent or below the ask threshold."""
        out = []
        for name in ("piece_type", "karat", "size", "colour"):
            a: Attr = getattr(self, name)
            if name == "size" and self.piece_type.value not in ("ring", "bracelet", "bangle", "necklace"):
                continue
            if not a.present or a.confidence < ask_below:
                out.append(name)
        # A stone without a carat weight cannot be priced per carat (pearls are priced per piece).
        if self.stones.present and any(x.carat_each is None and x.type != "pearl" for x in self.stones.value
                                       if x.role == "center"):
            out.append("stone_carat")
        return out
