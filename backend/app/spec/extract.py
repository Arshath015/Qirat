"""extract_spec orchestration: rules first, LLM fills the gaps, merge with any earlier spec.

Retry / JSON-repair / fallback-model / safe-degradation logic ported from SpecVision AI's
extraction.py. Confidence is computed here from where a value came from, never asked of the LLM.
"""
from __future__ import annotations

import json
import re
from decimal import Decimal
from enum import Enum
from typing import Literal

from pydantic import BaseModel, ValidationError, field_validator

from app.config import Settings
from app.llm.base import LLMProvider, LLMProviderError

from . import rules
from .photo import analyze_photo
from .schema import CONF_ANSWER, CONF_INFERRED, CONF_PHOTO, CONF_STATED, KARATS, Attr, Source, Spec, StoneSpec


class Method(str, Enum):
    RULES_ONLY = "rules_only"
    LLM = "llm"
    LLM_REPAIRED = "llm_repaired"
    LLM_FALLBACK_MODEL = "llm_fallback_model"
    DEGRADED_TO_RULES = "degraded_to_rules"


class RawStone(BaseModel):
    model_config = {"extra": "forbid"}
    type: str
    count: int = 1
    carat_each: Decimal | None = None
    quality: str | None = None
    shape: str | None = None
    role: Literal["center", "side"] = "center"


class RawSpec(BaseModel):
    """Strict schema for the LLM's JSON. Values only: no confidence, no prices."""

    model_config = {"extra": "forbid"}
    piece_type: Literal["ring", "necklace", "bracelet", "earrings", "pendant", "bangle", "other"] | None = None
    metal: Literal["gold", "platinum", "silver"] | None = None
    karat: int | None = None
    colour: Literal["yellow", "white", "rose"] | None = None
    stones: list[RawStone] = []
    style_notes: str | None = None
    engraving: str | None = None

    @field_validator("karat")
    @classmethod
    def _valid_karat(cls, v):
        if v is not None and v not in KARATS:
            raise ValueError(f"karat must be one of {KARATS}")
        return v


SYSTEM_PROMPT = (
    "You extract a structured custom-jewellery spec from a customer request (English or Arabic, "
    "optionally with a photo). Extract only what is stated or clearly visible; use null for anything "
    "unknown and never invent values. Never output prices. Respond with ONLY a JSON object with keys: "
    'piece_type ("ring"|"necklace"|"bracelet"|"earrings"|"pendant"|"bangle"|"other"|null), '
    'metal ("gold"|"platinum"|"silver"|null), karat (24|22|21|18|14|9|null), '
    'colour ("yellow"|"white"|"rose"|null), '
    'stones ([{"type": str, "count": int, "carat_each": number|null, "quality": str|null, '
    '"shape": str|null, "role": "center"|"side"}]), style_notes (string|null), engraving (string|null).'
)


class ExtractionResult(BaseModel):
    spec: Spec
    method: Method
    events: list[str] = []


def _strip_fences(text: str) -> str:
    text = re.sub(r"^```(?:json)?\s*", "", text.strip())
    return re.sub(r"\s*```$", "", text).strip()


def _call_llm(llm: LLMProvider, user: str, model: str | None, attempts: int, events: list[str],
              image: bytes | None, image_mime: str) -> tuple[RawSpec | None, bool]:
    """Returns (parsed, repaired). ``repaired`` is True when a retry was needed."""
    last = ""
    for attempt in range(1, attempts + 1):
        prompt = user if attempt == 1 or not last else (
            f"{user}\n\nYour previous reply was invalid ({last}). Return corrected JSON matching the schema.")
        try:
            raw = llm.generate_json(SYSTEM_PROMPT, prompt, model=model, image=image, image_mime=image_mime)
        except LLMProviderError as e:
            last = str(e)
            events.append(f"llm_call_failed model={model} attempt={attempt}: {last}")
            continue
        try:
            parsed = RawSpec.model_validate(json.loads(_strip_fences(raw)))
            if attempt > 1:
                events.append(f"json_repaired on attempt {attempt}")
            return parsed, attempt > 1
        except (json.JSONDecodeError, ValidationError) as e:
            last = f"{e.__class__.__name__}: {str(e)[:160]}"
            events.append(f"invalid_llm_output model={model} attempt={attempt}: {last}")
    return None, False


def _literal(value, text: str) -> bool:
    return str(value).lower() in rules.prepare(text)


def _set(attr: Attr, value, conf: float, source: Source) -> None:
    attr.value, attr.confidence, attr.source = value, conf, source


def _from_rules(text: str) -> Spec:
    r = rules.extract_rules(text)
    spec = Spec()
    for name in ("piece_type", "metal", "karat", "colour", "budget_aed"):
        if r[name] is not None:
            _set(getattr(spec, name), r[name], CONF_STATED, Source.TEXT)
    if r["stones"]:
        _set(spec.stones, r["stones"], CONF_STATED, Source.TEXT)
    if r["size"]:
        _set(spec.size, r["size"], CONF_STATED, Source.TEXT)
    if r["karat"] and spec.metal.value is None:
        _set(spec.metal, "gold", CONF_INFERRED, Source.TEXT)  # a karat figure implies gold
    if text.strip():
        _set(spec.style_notes, text.strip()[:300], CONF_STATED, Source.TEXT)
    return spec


def _fill_from_llm(spec: Spec, raw: RawSpec, text: str, has_image: bool) -> None:
    def conf_for(value) -> tuple[float, Source]:
        if value is not None and _literal(value, text):
            return CONF_STATED, Source.TEXT
        return (CONF_PHOTO, Source.PHOTO) if has_image else (CONF_INFERRED, Source.TEXT)

    for name in ("piece_type", "metal", "karat", "colour"):
        v = getattr(raw, name)
        attr: Attr = getattr(spec, name)
        if v is not None and not attr.present:
            _set(attr, v, *conf_for(v))
    if raw.stones and not spec.stones.present:
        stones = [StoneSpec(**s.model_dump()) for s in raw.stones]
        _set(spec.stones, stones, *conf_for(stones[0].type))
    if raw.engraving and not spec.engraving.present:
        _set(spec.engraving, raw.engraving, *conf_for(raw.engraving))
    if raw.style_notes and not spec.style_notes.present:
        _set(spec.style_notes, raw.style_notes, CONF_INFERRED, Source.TEXT)


def merge(old: Spec | None, new: Spec) -> Spec:
    """Keep the earlier value unless the new one is at least as confident."""
    if old is None:
        return new
    out = old.model_copy(deep=True)
    for name in ("piece_type", "metal", "karat", "colour", "stones", "size", "style_notes", "engraving", "budget_aed"):
        n: Attr = getattr(new, name)
        o: Attr = getattr(out, name)
        if name == "style_notes" and o.present:
            continue  # a short reply must not overwrite the original brief
        if n.present and (not o.present or n.confidence >= o.confidence):
            setattr(out, name, n)
    out.reference_images = list(dict.fromkeys([*out.reference_images, *new.reference_images]))
    out.photo = new.photo or out.photo
    out.version = old.version + 1
    return out


def extract(text: str, *, llm: LLMProvider | None, settings: Settings, image: bytes | None = None,
            image_mime: str = "image/jpeg", existing: Spec | None = None, language: str = "en",
            answering_field: str | None = None, reference_images: list[str] | None = None) -> ExtractionResult:
    events: list[str] = []
    refresh = lambda s: s.refresh(settings.ask_below_confidence, settings.flag_below_confidence)  # noqa: E731

    if answering_field:  # a direct reply to a question: confidence 1.0, only that field
        piece = existing.piece_type.value if existing else None
        v = rules.parse_answer(answering_field, text, piece)
        if v is None:
            events.append(f"could not parse an answer for {answering_field!r}")
        if answering_field == "stone_carat":
            base = existing.model_copy(deep=True) if existing else Spec()
            if v is not None and base.stones.present:
                for s in base.stones.value:
                    if s.role == "center":
                        s.carat_each = v
                _set(base.stones, base.stones.value, CONF_ANSWER, Source.CUSTOMER_ANSWER)
            base.version += 1
            base.language = language
            return ExtractionResult(spec=refresh(base), method=Method.RULES_ONLY, events=events)
        spec = Spec()
        if v is not None:
            _set(getattr(spec, answering_field), v, CONF_ANSWER, Source.CUSTOMER_ANSWER)
        merged = merge(existing, spec)
        merged.language = language
        return ExtractionResult(spec=refresh(merged), method=Method.RULES_ONLY, events=events)

    spec = _from_rules(text)
    spec.language = language
    spec.reference_images = list(reference_images or [])
    method = Method.RULES_ONLY
    if image is not None:  # read what the photo shows with classical CV; the customer's words always win
        spec.photo = analyze_photo(image)
        if spec.photo.metal_colour and not spec.colour.present:
            _set(spec.colour, spec.photo.metal_colour, spec.photo.colour_confidence, Source.PHOTO)

    gaps = any(not getattr(spec, n).present for n in ("piece_type", "karat", "colour")) or image is not None
    if llm is not None and gaps:
        user = f'Customer request:\n"""\n{text}\n"""'
        raw, repaired = _call_llm(llm, user, None, settings.llm_max_retries, events, image, image_mime)
        used = Method.LLM_REPAIRED if repaired else Method.LLM
        if raw is None and image is None:
            raw, _ = _call_llm(llm, user, settings.llm_fallback_model, 1, events, None, image_mime)
            used = Method.LLM_FALLBACK_MODEL
        if raw is not None:
            _fill_from_llm(spec, raw, text, image is not None)
            method = used
        else:
            method = Method.DEGRADED_TO_RULES
            events.append("LLM unavailable; used deterministic rules only")

    merged = merge(existing, spec)
    return ExtractionResult(spec=refresh(merged), method=method, events=events)
