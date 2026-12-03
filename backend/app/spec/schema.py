"""The structured spec. Every field is {value, confidence, source}; absent means value=None, confidence=0.

Confidence is computed by code (literal in the text vs inferred vs seen in a photo), never self-reported by the LLM.
"""
from __future__ import annotations

from decimal import Decimal
from enum import Enum
from typing import Generic, Literal, TypeVar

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
BANGLE_IN_RANGE = (1.8, 3.6)
SIZED_PIECES = ("ring", "bangle")  # the only pieces where a size has to be right; a necklace, bracelet, pendant or earrings can be loose

CONF_STATED = 0.9  # literally in the customer's words
CONF_ANSWER = 1.0  # the customer answered a direct question
CONF_INFERRED = 0.65  # LLM inferred from context
CONF_PHOTO = 0.6  # read from the photo
HEDGE_CAP = 0.5  # a value stated with a hedge ("18 I think?") never rises above this, whatever was parsed: below every ask threshold
KARAT_ASK_BELOW = 0.75  # karat drives the price: never accept a guess, ask unless it was stated or confirmed


class PhotoReading(BaseModel):
    """Photo findings from classical CV and their independent vision-model check."""

    available: bool = False
    vision_check: Literal["confirmed", "review", "unavailable"] = "unavailable"
    metal_colour: str | None = None  # rose | yellow | white | two_tone, or None when unclear
    colour_confidence: float = 0.0
    tones: list[str] = Field(default_factory=list)  # every tone seen: ["rose", "white"] for a two-tone piece
    tone_share: dict[str, float] = Field(default_factory=dict)
    # boxes drawn over the photo for the jeweller, in 0..1 of the image: kind (piece | metal | centre_stone | stone | stone_cluster),
    # the spec field it supports, a label and x, y, w, h
    annotations: list[dict] = Field(default_factory=list)
    visible_stones: int | None = None
    warnings: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


class Source(str, Enum):
    PHOTO = "photo"
    TEXT = "text"
    CUSTOMER_ANSWER = "customer_answer"
    CUSTOMER_MODIFICATION = "customer_modification"  # what the customer WANTS changed, as opposed to what the photo shows
    STOCK = "stock"  # attributes already recorded on a selected inventory piece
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


class Prov(BaseModel):
    """Where one detail of one stone came from, and how sure we are."""

    confidence: float = 0.0
    source: str | None = None  # a Source value
    hedged: bool = False


class StoneSpec(BaseModel):
    type: str
    count: int = 1
    carat_each: Decimal | None = None
    quality: str | None = None
    shape: str | None = None
    setting: str | None = None
    role: str = "center"  # center | side
    # Per-field provenance ("type", "count", "carat"). A customer's answer about ONE detail of ONE stone only ever
    # touches that entry, so it cannot confirm anything else the agent or the photo had guessed.
    prov: dict[str, Prov] = Field(default_factory=dict)

    def p(self, field: str) -> Prov:
        return self.prov.get(field) or Prov()

    def set_field(self, field: str, confidence: float, source: str, hedged: bool = False) -> None:
        self.prov[field] = Prov(confidence=confidence, source=source, hedged=hedged)

    @property
    def count_known(self) -> bool:
        """A centre stone is one stone. A side stone's count is known only once someone (photo, customer, jeweller) gave it:
        the model's default of 1 is a placeholder, and no question may print it as if it were a figure."""
        return self.role != "side" or "count" in self.prov

    def stamp(self, confidence: float, source: str) -> None:
        """Give every detail that has a value the same provenance (used when a stone is first read)."""
        for f in ("type", "count", "carat"):
            if f == "carat" and self.carat_each is None:
                continue
            if f == "type" and self.type in ("", "unknown"):
                continue
            self.prov[f] = Prov(confidence=confidence, source=source)

    @property
    def claimed(self) -> bool:
        """True if the customer (or the jeweller) said something about this stone. A stone only seen in a photo is not."""
        return any(p.source not in (None, "photo") for p in self.prov.values())


class SizeSpec(BaseModel):
    kind: str  # ring_size_ae (US numbers) | bangle_in (inside diameter, inches) | length_cm | diameter_mm
    number: Decimal


FIELDS = ("piece_type", "metal", "karat", "colour", "stones", "size", "style_notes", "engraving", "budget_aed",
          "centre_stone_change", "stone_count_change")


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
    stone_type_candidates: list[str] = Field(default_factory=list)
    stone_type_both_clarify: bool = False
    size: Attr[SizeSpec] = Field(default_factory=Attr)
    style_notes: Attr[str] = Field(default_factory=Attr)
    soft_colour_preferences: list[str] = Field(default_factory=list)
    engraving: Attr[str] = Field(default_factory=Attr)
    budget_aed: Attr[Decimal] = Field(default_factory=Attr)  # customer-supplied, not agent-generated
    budget_scope: Literal["total", "per_piece"] = "total"
    centre_stone_change: Attr[str] = Field(default_factory=Attr)  # "smaller" | "larger" relative to the reference
    # how many side stones the customer WANTS when that differs from what the photo shows (e.g. 3 instead of the photo's 5);
    # kept apart from the photo reading, like centre_stone_change
    stone_count_change: Attr[int] = Field(default_factory=Attr)
    # the customer said "6 or 7": neither is chosen for them. Kept so the next question can offer exactly those two.
    size_candidates: list[Decimal] = Field(default_factory=list)
    karat_candidates: list[int] = Field(default_factory=list)  # likewise "18 or 21" for the karat
    carat_candidates: list[Decimal] = Field(default_factory=list)  # likewise "3 or 4" for the centre stone's carat
    carat_range: list[Decimal] = Field(default_factory=list)  # approximate interval, not competing carat choices
    # the customer does not know their ring or bangle size ("I'll try it on in the shop"): not asked again; the quote says the size
    # is still to be confirmed and the jeweller settles it before the piece is made
    size_deferred: bool = False
    # the customer picked a stock piece but wants it changed ("the 2nd one, but in 22K"): a custom piece made like that one
    # "idk, I want just like the image": the centre stone's size is left to the jeweller, who matches it to the photo; the estimate then
    # leaves that stone out and says so
    carat_deferred: bool = False
    based_on_sku: str | None = None
    based_on_name: str | None = None
    budget_flex: str | None = None  # the customer's answer to "is the budget fixed?": "fixed" | "flexible"
    # the customer wants to see the same piece in two karats ("9K and 18K", "give me both"): quoted as two options side by side,
    # decided together by the jeweller (a bundle of kind "karats")
    karat_options: list[int] = Field(default_factory=list)
    reference_images: list[str] = Field(default_factory=list)
    photo: PhotoReading | None = None
    flags: list[str] = Field(default_factory=list)
    overall_confidence: float = 0.0

    def photo_conflict(self) -> str | None:
        """The photo shows a metal tone the customer's own words do not ask for (e.g. white-gold parts in a photo of a ring
        the customer wants in full rose gold). The customer's words win; the jeweller is told about the difference."""
        ph = self.photo
        if not (ph and ph.available and ph.tones and self.colour.present
                and self.colour.source in (Source.TEXT, Source.CUSTOMER_ANSWER, Source.STOCK, Source.JEWELLER_EDIT)):
            return None
        extra = [t for t in ph.tones if t != self.colour.value]
        if not extra:
            return None
        names = {"rose": "rose gold", "yellow": "yellow gold", "white": "white gold"}
        seen = " and ".join(names.get(t, t) for t in ph.tones)
        return (f"The photo shows {seen}, but the customer asked for {names.get(self.colour.value, self.colour.value)}. "
                "Confirm which they want.")

    def centre_stone(self) -> "StoneSpec | None":
        return next((x for x in self.stones.value or [] if x.role == "center"), None)

    def claimed_side_stones(self) -> "list[StoneSpec]":
        """Side stones the customer (or jeweller) actually mentioned: these are priced, so they must be fully specified.
        Side stones only the photo shows are listed for the jeweller instead (see photo_stone_note)."""
        return [x for x in self.stones.value or [] if x.role == "side" and x.claimed]

    def side_target(self, field: str = "side_stone_carat") -> "StoneSpec | None":
        """The side stone a side-stone question is about: the first one still missing / unsure about that detail."""
        for x in self.claimed_side_stones():
            if field == "side_stone_type" and (x.type in ("", "unknown") or x.p("type").confidence < KARAT_ASK_BELOW):
                return x
            if field == "side_stone_carat" and x.type not in ("", "unknown", "pearl") and (
                    x.carat_each is None or x.p("carat").confidence < 0.6):
                return x
        return next(iter(self.claimed_side_stones()), None)

    def sync_stones(self) -> None:
        """Stamp legacy stones that have no provenance, and set the aggregate ``stones`` attr from the CENTRE stone's weakest
        detail (type, and carat when known), so one weak detail is not hidden behind a strong one."""
        stones = self.stones.value or []
        for s in stones:
            if not s.prov:
                s.stamp(self.stones.confidence or CONF_STATED, self.stones.source.value if self.stones.source else "text")
        if not stones:
            return
        centre = self.centre_stone() or stones[0]
        fields = ["type"] + (["carat"] if centre.carat_each is not None and centre.type != "pearl" else [])
        provs = [centre.p(f) for f in fields]
        low = min(provs, key=lambda x: x.confidence)
        self.stones.confidence = low.confidence
        self.stones.hedged = any(x.hedged for x in provs)
        if low.source:
            self.stones.source = Source(low.source)

    def refresh(self, ask_below: float = 0.6, flag_below: float = 0.75) -> "Spec":
        """Recompute flags and overall confidence from the field confidences."""
        self.sync_stones()
        if self.size.present:
            self.size_candidates = []
            self.size_deferred = False
        c = self.centre_stone()
        if c is not None and c.carat_each is not None and not self.carat_range:
            self.carat_candidates = []
            self.carat_deferred = False
        if self.karat.present and not self.karat.hedged:
            self.karat_candidates = []
            self.karat_options = []
        flags: list[str] = []
        for name in ("piece_type", "karat", "colour", "stones", "size"):
            a: Attr = getattr(self, name)
            if not a.present:
                if name == "size" and self.piece_type.value not in SIZED_PIECES:
                    continue
                if name == "karat" and self.karat_options:
                    continue  # only an explicitly resolved multi-karat request is quoted as both options
                if name == "size" and self.size_deferred:
                    flags.append("size_unconfirmed")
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
        if any(s.role == "side" and s.claimed and not s.count_known for s in self.stones.value or []):
            flags.append("side_stones:count_unknown")  # said to be there, number never given: not priced as a figure
        if self.photo and self.photo.available:
            if self.photo.visible_stones and not self.stones.present:
                flags.append("photo:stones_visible")  # the photo shows stones the customer did not mention
            if any(s.role == "side" and not s.claimed for s in self.stones.value or []):
                flags.append("photo:side_stones_unconfirmed")  # seen in the photo, never confirmed or priced
            if self.stone_count_change.present:
                flags.append("customer_change:stone_count")  # differs from the photo: the jeweller sees both
            if self.photo_conflict():
                flags.append("photo:colour_conflict")
            elif self.photo.metal_colour == "two_tone" and not self.colour.present:
                flags.append("photo:two_tone")
            if self.photo.warnings:
                flags.append("photo:low_quality")
        if self.carat_deferred and self.centre_stone() is not None:
            flags.append("stone_size_unconfirmed")  # the jeweller matches the centre stone's size to the photo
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
            lo, hi = (RING_SIZE_RANGE if kind == "ring_size_ae" else BANGLE_IN_RANGE if kind == "bangle_in" else LENGTH_CM_RANGE)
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
        if field == "side_stone_type":
            return not any(x.type not in ("", "unknown") for x in self.claimed_side_stones())
        if field == "side_stone_carat":
            return any(x.carat_each is None for x in self.claimed_side_stones())
        if field == "stone_type":  # "unknown" is the model saying it cannot tell: that is no answer
            return not any(x.role == "center" and x.type not in ("", "unknown") for x in self.stones.value or [])
        return not getattr(self, field).present

    def needs_question(self, ask_below: float = 0.6) -> list[str]:
        """Required fields that are absent or below the ask threshold."""
        out = []
        for name in ("piece_type", "karat", "size", "colour"):
            a: Attr = getattr(self, name)
            if name in ("karat", "colour") and self.metal.present and self.metal.value != "gold":
                continue  # karat and gold colour do not apply to platinum or silver
            if name == "size" and (self.piece_type.value not in SIZED_PIECES or self.size_deferred):
                continue
            if name == "karat" and self.karat_options:
                continue  # two karats were asked for: both are quoted
            floor = max(ask_below, KARAT_ASK_BELOW) if name == "karat" else ask_below
            if not a.present or a.confidence < floor:
                out.append(name)
        centre = self.centre_stone()
        if self.stone_type_candidates and centre is None:
            out.append("stone_type")
        # "make the centre stone smaller" implies a centre stone: we need to know which one before we can size or price it.
        if self.centre_stone_change.present and centre is None:
            out.append("stone_type")
        if centre is not None:
            # a stone TYPE that only the photo or the model suggested is price-driving and easy to get wrong (ruby, pink
            # sapphire, spinel...): it is asked as its own question, never accepted because something else was confirmed
            if centre.p("type").confidence < max(ask_below, KARAT_ASK_BELOW):
                out.append("stone_type")
            # A stone without a carat weight cannot be priced per carat (pearls are priced per piece); a hedged one is re-asked.
            if (centre.type != "pearl" and not self.carat_deferred
                    and (centre.carat_each is None or centre.p("carat").confidence < ask_below)):
                out.append("stone_carat")
        # ANY stone that is priced needs its type and weight settled first (F3.3: a case with only side stones was priced
        # without asking and failed with "Carat weight needed to price diamond x3")
        side_type_open = any(x.type in ("", "unknown") or x.p("type").confidence < max(ask_below, KARAT_ASK_BELOW)
                             for x in self.claimed_side_stones())
        if side_type_open:
            out.append("side_stone_type")
        if any(x.type not in ("", "unknown", "pearl") and (x.carat_each is None or x.p("carat").confidence < ask_below)
               for x in self.claimed_side_stones()):
            out.append("side_stone_carat")
        return list(dict.fromkeys(out))
