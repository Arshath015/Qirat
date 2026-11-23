"""extract_spec orchestration: deterministic rules, OpenCV photo reading, then the LLM reads the message (and the photo)
with context, and everything is merged with what was already known.

Retry / JSON-repair / fallback-model / safe-degradation logic ported from SpecVision AI's extraction.py. Confidence is
computed here from where a value came from (stated, answered, inferred, seen in a photo), never asked of the LLM, and the
customer's own words always outrank a guess.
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

from . import hedge, rules
from .photo import analyze_photo
from .schema import (
    CONF_ANSWER, CONF_INFERRED, CONF_PHOTO, CONF_STATED, HEDGE_CAP, KARATS, Attr, Source, Spec, StoneSpec,
)


class Method(str, Enum):
    RULES_ONLY = "rules_only"
    LLM = "llm"
    LLM_REPAIRED = "llm_repaired"
    LLM_FALLBACK_MODEL = "llm_fallback_model"
    DEGRADED_TO_RULES = "degraded_to_rules"


class RawStone(BaseModel):
    model_config = {"extra": "forbid"}
    type: str
    count: int | None = None  # None = the model did not say; never a silent 1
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
    budget_aed: Decimal | None = None
    centre_stone_change: Literal["smaller", "larger"] | None = None
    accepts_suggestion: bool | None = None

    @field_validator("karat")
    @classmethod
    def _valid_karat(cls, v):
        if v is not None and v not in KARATS:
            raise ValueError(f"karat must be one of {KARATS}")
        return v

    @field_validator("budget_aed")
    @classmethod
    def _positive_budget(cls, v):
        if v is not None and v <= 0:
            raise ValueError("budget must be positive")
        return v


SYSTEM_PROMPT = (
    "You read messages from customers of a jewellery shop in Dubai (English, Arabic or mixed) and extract a structured "
    "spec. A reference photo may be attached: when the customer says 'like this' they mean the photo. Extract only what is "
    "stated, clearly implied, or clearly visible; use null for anything unknown and NEVER invent values. The customer's words "
    "always override the photo. You also receive what is already known and what the shop just asked, so a short reply such as "
    "'18' or 'yes' can be understood. Never output prices you made up. Respond with ONLY a JSON object with keys: "
    'piece_type ("ring"|"necklace"|"bracelet"|"earrings"|"pendant"|"bangle"|"other"|null), '
    'metal ("gold"|"platinum"|"silver"|null), karat (24|22|21|18|14|9|null; only if stated), '
    'colour ("yellow"|"white"|"rose"|null; the metal colour), '
    'stones ([{"type": "diamond"|"ruby"|"sapphire"|"emerald"|"pearl"|"moissanite"|"unknown", "count": int, '
    '"carat_each": number|null, "quality": str|null, "shape": str|null, "role": "center"|"side"}]; the MAIN stone has role '
    '"center"; give carat_each only if stated; if the stone TYPE is not stated and not certain from the photo (a pink stone '
    'could be a ruby, pink sapphire, spinel or tourmaline) use "unknown", never guess), style_notes (short words about the style/setting, or null), '
    'engraving (string|null), budget_aed (number|null; the customer\'s budget in AED, "around 5,000" means 5000), '
    'centre_stone_change ("smaller"|"larger"|null; when the customer wants the centre stone changed relative to the reference), '
    'accepts_suggestion (true|false|null; only when the shop made a suggestion and the customer answered it).'
)


class ExtractionResult(BaseModel):
    spec: Spec
    method: Method
    events: list[str] = []
    accepts_suggestion: bool = False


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
    for name in ("piece_type", "metal", "karat", "colour", "budget_aed", "centre_stone_change"):
        if r[name] is not None:
            _set(getattr(spec, name), r[name], CONF_STATED, Source.TEXT)
    if r["stones"]:
        _set_stones(spec, r["stones"], CONF_STATED, Source.TEXT)
    if r["size"]:
        _set(spec.size, r["size"], CONF_STATED, Source.TEXT)
    if r["karat"] and spec.metal.value is None:
        _set(spec.metal, "gold", CONF_INFERRED, Source.TEXT)  # a karat figure implies gold
    engraving = rules.extract_engraving(text)
    if engraving:
        _set(spec.engraving, engraving, CONF_STATED, Source.TEXT)
    if text.strip():
        _set(spec.style_notes, text.strip()[:300], CONF_STATED, Source.TEXT)
    return spec


def _fill_from_llm(spec: Spec, raw: RawSpec, text: str, has_image: bool) -> None:
    def conf_for(value) -> tuple[float, Source]:
        if value is not None and _literal(value, text):
            return CONF_STATED, Source.TEXT
        return (CONF_PHOTO, Source.PHOTO) if has_image else (CONF_INFERRED, Source.TEXT)

    for name in ("piece_type", "metal", "karat", "colour", "centre_stone_change"):
        v = getattr(raw, name)
        attr: Attr = getattr(spec, name)
        if name == "metal" and v in ("platinum", "silver") and not _literal(v, text):
            # a white metal in a photo is NOT platinum just because the model guessed so: the shop's pieces are gold unless the customer
            # says otherwise (a guessed platinum made a normal white-gold request unpriceable and sent it to "needs attention")
            v = "gold"
        if v is not None and not attr.present:
            _set(attr, v, *conf_for(v))
    if raw.budget_aed is not None and not spec.budget_aed.present:
        # the model's budget is only accepted when the customer's text quotes that number next to a currency or a budget
        # word; "around 6 or 7" (a size) must never become a budget just because a model read it that way
        stated = any(raw.budget_aed == n for n in _numbers(text))
        if stated and rules.has_money_signal(rules.prepare(text)):
            _set(spec.budget_aed, raw.budget_aed, CONF_STATED, Source.TEXT)
    if raw.stones:  # per role: what the text already gave wins, the model only adds a role that is still missing
        have = {s.role for s in spec.stones.value or []}
        wanted = [s for s in raw.stones if s.role not in have]
        add = [StoneSpec(**{**s.model_dump(), "count": s.count or 1}) for s in wanted]
        if add:
            conf, src = conf_for(add[0].type)
            stated = {int(n) for n in _numbers(text) if n == int(n)}
            for s, r in zip(add, wanted):
                s.stamp(conf, src.value)
                # a count is the customer's only if their words contain it; the model's guess (or its default of 1) is not
                if r.count is None or r.count not in stated:
                    s.prov.pop("count", None)
            _set_stones(spec, [*(spec.stones.value or []), *add], spec.stones.confidence or conf,
                        spec.stones.source or src, stamp=False)
    if raw.engraving and not spec.engraving.present:
        _set(spec.engraving, raw.engraving, *conf_for(raw.engraving))
    if raw.style_notes and not spec.style_notes.present:
        _set(spec.style_notes, raw.style_notes, CONF_INFERRED, Source.TEXT)


def _set_stones(spec: Spec, stones: list[StoneSpec], conf: float, source: Source, stamp: bool = True) -> None:
    if stamp:
        for s in stones:
            s.stamp(conf, source.value)
    _set(spec.stones, stones, conf, source)


def merge_stones(old: Attr, new: Attr) -> Attr:
    """Combine stones detail by detail. A newer reading replaces a detail only if it is at least as confident, and a
    customer's answer about the centre stone never removes the other stones (halo, pave, side stones from the photo)."""
    if not new.present:
        return old
    if not old.present:
        return new
    out = old.model_copy(deep=True)
    stones: list[StoneSpec] = out.value
    for ns in new.value:
        target = next((s for s in stones if s.role == ns.role), None)
        if target is None:
            stones.append(ns.model_copy(deep=True))
            continue
        for f, val in (("type", ns.type if ns.type not in ("", "unknown") else None), ("count", ns.count),
                       ("carat", ns.carat_each)):
            if val is None:
                continue
            if f == "type":
                cur = target.type if target.type not in ("", "unknown") else None
            elif f == "count":
                cur = target.count if "count" in target.prov else None
            else:
                cur = target.carat_each
            if cur is not None and val == cur and ns.p(f).confidence < CONF_STATED:
                continue  # the model re-guessing what it already guessed is not new evidence: keep the original provenance
            if cur is None or ns.p(f).confidence >= target.p(f).confidence:
                if f == "type":
                    target.type = val
                elif f == "count":
                    target.count = val
                else:
                    target.carat_each = val
                target.prov[f] = ns.p(f) if f in ns.prov else target.p(f)
        for f in ("quality", "shape", "setting"):
            if getattr(target, f) is None and getattr(ns, f) is not None:
                setattr(target, f, getattr(ns, f))
    out.confidence, out.source = min(old.confidence, new.confidence), new.source or old.source
    return out


def add_photo_side_stones(spec: Spec) -> None:
    """The photo shows N small stones (halo, pave, channel...). Keep them as their own side-stone entry at low confidence,
    type unknown, so they are neither lost nor priced until someone confirms them."""
    ph = spec.photo
    if not (ph and ph.available and ph.visible_stones):
        return
    stones = list(spec.stones.value or [])
    for s in stones:
        if s.role == "side" and not s.count_known:  # the customer said "pave" but not how many: the photo's count, as such
            s.count = ph.visible_stones
            s.set_field("count", 0.4, Source.PHOTO.value)
    if any(s.role == "side" for s in stones):
        return
    side = StoneSpec(type="unknown", count=ph.visible_stones, role="side")
    side.set_field("count", 0.4, Source.PHOTO.value)
    stones.append(side)
    if spec.stones.present:
        spec.stones.value = stones
    else:
        _set(spec.stones, stones, 0.4, Source.PHOTO)


def record_stone_count_change(spec: Spec, text: str = "") -> None:
    """The customer asked for N side stones and the photo shows a different number: that is a modification request, not a
    reading of the photo. Keep it in its own field (source customer_modification) and stamp the stone's count with the same
    source, so the jeweller sees both "photo: 5" and "customer wants: 3" instead of a photo-sourced 3."""
    ph = spec.photo
    if not (ph and ph.available and ph.visible_stones):
        return
    # only a count the customer's OWN words state counts as a request: not a default, a model guess, or a number that only
    # appeared in one of our own questions (F2-1: a placeholder "1" was read back as "the customer wants 1 stone")
    said = {s.count for s in (rules.extract_rules(text)["stones"] or []) if s.role == "side"} if text else set()
    for s in spec.claimed_side_stones():
        p = s.p("count")
        if p.source in (None, "photo") or s.count == ph.visible_stones or s.count is None or s.count not in said:
            continue
        if p.source != Source.JEWELLER_EDIT.value:
            s.set_field("count", p.confidence, Source.CUSTOMER_MODIFICATION.value, p.hedged)
        spec.stone_count_change.value, spec.stone_count_change.source = s.count, Source.CUSTOMER_MODIFICATION
        spec.stone_count_change.confidence, spec.stone_count_change.hedged = p.confidence, p.hedged
        return


def _note_size_candidates(spec: Spec, text: str, asked: list[str]) -> None:
    if not spec.is_missing("size"):
        return
    t = rules.prepare(text)
    if "size" in asked or re.search(r"\bsize\b|مقاس|قياس", t):
        alts = rules.extract_size_alternatives(t)
        if alts:
            spec.size_candidates = alts


def apply_corrections(existing: Spec | None, text: str) -> tuple[Spec | None, list[str]]:
    """The customer corrects something they already told us ("no, make it 22K", "rose gold instead", "a 3 carat stone", "budget 10k").
    Normal reading only fills what is missing; a correction is an explicit statement, so it replaces what was there. Only values the
    words actually state are taken (never the whole sentence as style notes). Returns the new spec and the fields that changed."""
    if existing is None:
        return None, []
    new = _from_rules(text)
    out = existing.model_copy(deep=True)
    changed: list[str] = []
    for name in ("karat", "colour", "piece_type", "size", "budget_aed", "engraving"):
        a, cur = getattr(new, name), getattr(out, name)
        if a.present and (not cur.present or a.value != cur.value):
            cur.value, cur.confidence, cur.source, cur.hedged = a.value, CONF_ANSWER, Source.CUSTOMER_MODIFICATION, False
            changed.append(name)
    nc = new.centre_stone()
    if nc is not None:
        out.sync_stones()
        oc = out.centre_stone()
        if oc is None and nc.type not in ("", "unknown"):
            out.stones.value = [StoneSpec(type=nc.type, role="center", carat_each=nc.carat_each), *(out.stones.value or [])]
            out.stones.source = Source.CUSTOMER_MODIFICATION
            changed.append("centre_stone")
        elif oc is not None:
            adds = re.search(r"\b(?:add|also|plus|extra|another|additional|as well)\b", rules.prepare(text))
            if nc.type not in ("", "unknown") and nc.type != oc.type and adds:
                out.style_notes.value, out.style_notes.confidence = text.strip()[:200], CONF_ANSWER
                out.style_notes.source, out.style_notes.hedged = Source.CUSTOMER_MODIFICATION, False
                changed.append("customer_note")  # "add a diamond": a request for the jeweller, not a swap of the stone we have
            elif nc.type not in ("", "unknown") and nc.type != oc.type:
                oc.type = nc.type
                oc.set_field("type", CONF_ANSWER, Source.CUSTOMER_MODIFICATION.value, False)
                changed.append("centre_stone")
            if nc.carat_each is not None and nc.carat_each != oc.carat_each:
                oc.carat_each = nc.carat_each
                oc.set_field("carat", CONF_ANSWER, Source.CUSTOMER_MODIFICATION.value, False)
                changed.append("centre_stone")
    if nc is None:  # "with a 1 carat stone": a stone size with no stone named changes the centre stone's size
        m = re.search(r"(\d+(?:\.\d+)?)\s*(?:carat|ct)s?\b(?!\s*gold)", rules.prepare(text))
        oc = out.centre_stone()
        if m and oc is not None and Decimal("0.05") <= Decimal(m.group(1)) <= Decimal("10") and Decimal(m.group(1)) != oc.carat_each:
            oc.carat_each = Decimal(m.group(1))
            oc.set_field("carat", CONF_ANSWER, Source.CUSTOMER_MODIFICATION.value, False)
            changed.append("centre_stone")
    if changed:
        out.size_deferred = out.size_deferred and "size" not in changed
        if "karat" in changed:
            out.karat_options, out.karat_candidates = [], []
        out.version += 1
    return out, changed


def _note_carat_deferred(spec: Spec, text: str, asked: list[str]) -> None:
    """'idk, I want just like the image' to 'what carat size?': the stone's size is left for the jeweller to match to the photo."""
    if "stone_carat" not in asked or not spec.is_missing("stone_carat") or spec.carat_candidates:
        return
    if rules.wants_detail_later(rules.prepare(text)):
        spec.carat_deferred = True


def _note_size_deferred(spec: Spec, text: str, asked: list[str]) -> None:
    """'I don't know my size' / 'I will try it on in the shop': a ring or bangle size can wait for the jeweller. Only when the size is
    what is being asked about (or named in the message), so 'I am not sure about the karat' never defers the size."""
    if not spec.is_missing("size") or spec.piece_type.value not in ("ring", "bangle") or spec.size_candidates:
        return
    t = rules.prepare(text)
    if ("size" in asked or re.search(r"\bsize\b|مقاس|قياس", t)) and rules.wants_size_later(t):
        spec.size_deferred = True


def _note_carat_candidates(spec: Spec, text: str, asked: list[str]) -> None:
    """'is 3 or 4 available?' to 'what carat size?': the two sizes are kept so the next question offers exactly those."""
    if "stone_carat" not in asked or not spec.is_missing("stone_carat"):
        return
    alts = [a for a in rules.extract_size_alternatives(rules.prepare(text)) if Decimal("0.05") <= a <= Decimal("10")]
    if len(alts) >= 2:
        spec.carat_candidates = alts[:2]


def _note_karat_candidates(spec: Spec, text: str, asked: list[str]) -> None:
    if spec.karat.present and not spec.karat.hedged:
        return  # a confirmed karat: nothing to compare (a hedged one, "18K I think?", is still open)
    t = rules.prepare(text)
    pair = rules.extract_karat_pair(t)
    if pair:  # "9K and 18K": asked for together
        spec.karat_candidates, spec.karat_options = pair, pair
        return
    alts = rules.extract_karat_alternatives(t, bare="karat" in asked)
    if alts:
        spec.karat_candidates = alts
    if len(spec.karat_candidates) == 2 and rules.wants_both(t):  # "9 or 18"... then "give me both"
        spec.karat_options = list(spec.karat_candidates)


def _numbers(text: str) -> list[Decimal]:
    from app.numcheck.check import extract_numbers
    return extract_numbers(text)


def describe(spec: Spec | None) -> str:
    """What is already known, in words, for the LLM's context (no prices)."""
    if spec is None:
        return "nothing yet"
    bits = []
    for name in ("piece_type", "metal", "karat", "colour", "budget_aed", "centre_stone_change"):
        a: Attr = getattr(spec, name)
        if a.present:
            bits.append(f"{name}={a.value}")
    for st in spec.stones.value or []:
        bits.append(f"{st.role} stone={st.type}" + (f" {st.carat_each}ct" if st.carat_each else ""))
    if spec.size.present:
        bits.append(f"size={spec.size.value.number}")
    return ", ".join(bits) or "nothing yet"


def merge(old: Spec | None, new: Spec) -> Spec:
    """Keep the earlier value unless the new one is at least as confident."""
    if old is None:
        return new
    out = old.model_copy(deep=True)
    for name in ("piece_type", "metal", "karat", "colour", "stones", "size", "style_notes", "engraving", "budget_aed",
                 "centre_stone_change", "stone_count_change"):
        n: Attr = getattr(new, name)
        o: Attr = getattr(out, name)
        if name == "style_notes" and o.present:
            continue  # a short reply must not overwrite the original brief
        if name == "stones":
            out.stones = merge_stones(o, n)
        elif (n.present and o.present and o.hedged and not n.hedged and n.value == o.value
              and n.confidence < CONF_STATED and n.source != Source.CUSTOMER_ANSWER):
            continue  # the model re-reading a hedged value from our own context is not the customer confirming it (F2-4)
        elif n.present and (not o.present or n.confidence >= o.confidence):
            setattr(out, name, n)
    out.reference_images = list(dict.fromkeys([*out.reference_images, *new.reference_images]))
    out.photo = new.photo or out.photo
    out.version = old.version + 1
    return out


def _cap_stone_field(stone: StoneSpec, field: str, text: str) -> None:
    if hedge.message_hedged(text):
        p = stone.p(field)
        stone.set_field(field, min(p.confidence, HEDGE_CAP), p.source or Source.CUSTOMER_ANSWER.value, True)


def _cap_if_hedged(attr: Attr, text: str, soft: bool = True) -> None:
    """An answer given with a hedge ("maybe half a carat?") keeps its value but is capped and marked unconfirmed."""
    if hedge.message_hedged(text, soft=soft):
        attr.confidence, attr.hedged = min(attr.confidence, HEDGE_CAP), True


def _answer_asked_fields(spec: Spec, text: str, asked: list[str], events: list[str]) -> None:
    """The customer replied to a question without quoting the field ("18 I think?"): read each field we just asked about
    from the clause that holds it, hedged or not. Only fills what is still missing or still unconfirmed."""
    piece = spec.piece_type.value
    clauses = hedge.clause_flags(text, soft=True)
    pair = bool(rules.extract_karat_pair(rules.prepare(text)))  # "18k and 14k": two karats asked for, neither is "the" answer
    todo = [f for f in asked if f not in ("budget_aed", "stone_type", "side_stone_type") and not (f == "karat" and pair)
            and (spec.is_missing(f) or _is_hedged(spec, f))]
    # a stone size volunteered with a carat word ("0.5 carat") is read even when another question was open; this is
    # only ever the cued (strict) reading, never a bare number
    volunteered = ("stone_carat" not in todo and spec.centre_stone() is not None and spec.is_missing("stone_carat"))
    used: set[int] = set()  # a clause that answered one question cannot answer another

    def apply(f: str, v, clause_hedged: bool) -> None:
        conf = HEDGE_CAP if clause_hedged else CONF_ANSWER
        if f in ("stone_carat", "side_stone_carat"):
            centre = _target(spec, f)
            if centre is None:
                return
            centre.carat_each = v
            centre.set_field("carat", conf, Source.CUSTOMER_ANSWER.value, clause_hedged)
        else:
            attr = getattr(spec, f)
            attr.value = v
            attr.confidence, attr.source, attr.hedged = conf, Source.CUSTOMER_ANSWER, clause_hedged
        events.append(f"read {f} from the reply")

    # pass 1: values with a cue ("size is maybe 7", "18k"): safe to assign even when several questions are open
    remaining = []
    for f in todo:
        for i, (clause, h) in enumerate(clauses):
            if i in used:
                continue
            v = rules.parse_answer(f, clause, piece, strict=True)
            if v is not None:
                used.add(i)
                apply(f, v, h)
                break
        else:
            remaining.append(f)
    if volunteered:
        for i, (clause, h) in enumerate(clauses):
            if i not in used:
                v = rules.parse_answer("stone_carat", clause, piece, strict=True)
                if v is not None:
                    used.add(i)
                    apply("stone_carat", v, h)
                    break
    # pass 2: a bare number ("18 I think?") is only an answer when exactly one numeric question is still open
    numeric = [f for f in remaining if f in ("karat", "size", "stone_carat", "side_stone_carat")]
    if len(numeric) == 1:
        f = numeric[0]
        for i, (clause, h) in enumerate(clauses):
            if i in used:
                continue
            v = rules.parse_answer(f, clause, piece)
            if v is not None:
                apply(f, v, h)
                break


def _take_side_type_answer(new: Spec, existing: Spec | None, asked: list[str]) -> str | None:
    """While the side stones' TYPE is the open question, a stone word in the reply answers it. Rules would read that word as
    a brand-new centre stone; drop that phantom (no carat, nothing else) so the request keeps its real shape."""
    if existing is None or existing.centre_stone() is not None:
        return None
    # asked about, or volunteered ("yes, diamond") while the only stones on the request are side stones of unknown type
    if "side_stone_type" not in asked and not any(
            s.type in ("", "unknown") for s in existing.claimed_side_stones()):
        return None
    phantom = new.centre_stone()
    if phantom is None or phantom.carat_each is not None:
        return None
    new.stones.value = [s for s in new.stones.value if s is not phantom]
    if not new.stones.value:
        new.stones.value, new.stones.confidence, new.stones.source = None, 0.0, None
    return phantom.type


def _target(spec: Spec, field: str) -> StoneSpec | None:
    """The stone a stone question is about: the centre stone, or the side stone still being specified."""
    return spec.side_target(field) if field.startswith("side_") else spec.centre_stone()


def _is_hedged(spec: Spec, field: str) -> bool:
    if field in ("stone_carat", "stone_type", "side_stone_carat", "side_stone_type"):
        c = _target(spec, field)
        return bool(c and c.p("carat" if field.endswith("carat") else "type").hedged)
    return getattr(spec, field).hedged


def extract(text: str, *, llm: LLMProvider | None, settings: Settings, image: bytes | None = None,
            image_mime: str = "image/jpeg", existing: Spec | None = None, language: str = "en",
            answering_field: str | None = None, reference_images: list[str] | None = None,
            asked: list[str] | None = None, suggestion: str | None = None,
            confirm_fields: list[str] | None = None) -> ExtractionResult:
    events: list[str] = []
    refresh = lambda s: s.refresh(settings.ask_below_confidence, settings.flag_below_confidence)  # noqa: E731

    if confirm_fields:  # a plain "yes" to "is it 18K?": the customer confirmed what we already had
        base = existing.model_copy(deep=True) if existing else Spec()
        for f in confirm_fields:
            if f in ("stone_carat", "stone_type", "side_stone_carat", "side_stone_type"):
                c = _target(base, f)
                if c is not None:
                    c.set_field("carat" if f.endswith("carat") else "type", CONF_ANSWER, Source.CUSTOMER_ANSWER.value, False)
                continue
            attr = getattr(base, f, None)
            if attr is not None and attr.present:
                attr.confidence, attr.source, attr.hedged = CONF_ANSWER, Source.CUSTOMER_ANSWER, False
        base.version += 1
        base.language = language
        return ExtractionResult(spec=refresh(base), method=Method.RULES_ONLY, events=events)

    if answering_field:  # a direct reply to a question: confidence 1.0, only that field
        piece = existing.piece_type.value if existing else None
        v = rules.parse_answer(answering_field, text, piece)
        if v is None:
            events.append(f"could not parse an answer for {answering_field!r}")
        if answering_field in ("side_stone_carat", "side_stone_type"):
            base = existing.model_copy(deep=True) if existing else Spec()
            target = _target(base, answering_field)
            if v is not None and target is not None:
                if answering_field == "side_stone_carat":
                    target.carat_each = v
                    target.set_field("carat", CONF_ANSWER, Source.CUSTOMER_ANSWER.value)
                    _cap_stone_field(target, "carat", text)
                else:
                    target.type = v
                    target.set_field("type", CONF_ANSWER, Source.CUSTOMER_ANSWER.value)
                    _cap_stone_field(target, "type", text)
            base.version += 1
            base.language = language
            return ExtractionResult(spec=refresh(base), method=Method.RULES_ONLY, events=events)
        if answering_field in ("stone_carat", "stone_type"):
            # An answer about ONE detail of the CENTRE stone updates that detail only: the other stones and the other
            # details of this stone keep their own value and confidence.
            base = existing.model_copy(deep=True) if existing else Spec()
            base.sync_stones()
            centre = base.centre_stone()
            if v is not None and answering_field == "stone_carat" and centre is not None:
                centre.carat_each = v
                centre.set_field("carat", CONF_ANSWER, Source.CUSTOMER_ANSWER.value)
                _cap_stone_field(centre, "carat", text)
            if v is not None and answering_field == "stone_type":
                if centre is None:
                    centre = StoneSpec(type=v, role="center")
                    base.stones.value = [centre, *(base.stones.value or [])]
                    base.stones.source = Source.CUSTOMER_ANSWER
                centre.type = v
                centre.set_field("type", CONF_ANSWER, Source.CUSTOMER_ANSWER.value)
                _cap_stone_field(centre, "type", text)
            base.version += 1
            base.language = language
            return ExtractionResult(spec=refresh(base), method=Method.RULES_ONLY, events=events)
        spec = Spec()
        if v is not None:
            _set(getattr(spec, answering_field), v, CONF_ANSWER, Source.CUSTOMER_ANSWER)
            _cap_if_hedged(getattr(spec, answering_field), text, soft=answering_field != "budget_aed")
        merged = merge(existing, spec)
        merged.language = language
        return ExtractionResult(spec=refresh(merged), method=Method.RULES_ONLY, events=events)

    spec = _from_rules(text)
    spec.language = language
    spec.reference_images = list(reference_images or [])
    method = Method.RULES_ONLY
    if image is not None:  # read what the photo shows with classical CV; the customer's words always win
        spec.photo = analyze_photo(image)
        # a single clear tone fills a missing colour; "two_tone" is not a colour we can quote, so it is left for the
        # customer to decide (and shown to the jeweller)
        if spec.photo.metal_colour in ("rose", "yellow", "white") and not spec.colour.present:
            _set(spec.colour, spec.photo.metal_colour, spec.photo.colour_confidence, Source.PHOTO)

    accepts = False
    if llm is not None and (text.strip() or image is not None):
        context = [f'Customer message:\n"""\n{text}\n"""', f"Already known: {describe(existing)}"]
        if asked:
            context.append(f"The shop just asked the customer about: {', '.join(asked)}.")
        if suggestion:
            context.append(f"The shop also suggested: {suggestion}. Set accepts_suggestion true only if the customer agrees.")
        if image is not None:
            context.append("A reference photo is attached. Describe the piece in it (type, metal colour, the main stone if "
                           "recognisable, style).")
        user = "\n".join(context)
        raw, repaired = _call_llm(llm, user, None, settings.llm_max_retries, events, image, image_mime)
        used = Method.LLM_REPAIRED if repaired else Method.LLM
        if raw is None:  # the photo model failed, or the primary: retry without the photo on the fallback model
            raw, _ = _call_llm(llm, user, settings.llm_fallback_model, 1, events, None, image_mime)
            used = Method.LLM_FALLBACK_MODEL
        if raw is not None:
            _fill_from_llm(spec, raw, text, image is not None)
            accepts = bool(raw.accepts_suggestion)
            method = used
        else:
            method = Method.DEGRADED_TO_RULES
            events.append("LLM unavailable; used deterministic rules only")

    side_type_answer = _take_side_type_answer(spec, existing, asked or [])
    add_photo_side_stones(spec)
    hedge.apply_hedges(spec, text, asked)
    merged = merge(existing, spec)
    if side_type_answer:  # "diamonds", said in answer to "what kind of stones?": it types the side stones, nothing else
        target = merged.side_target("side_stone_type")
        if target is not None:
            target.type = side_type_answer
            target.set_field("type", CONF_ANSWER, Source.CUSTOMER_ANSWER.value, hedge.message_hedged(text))
            if hedge.message_hedged(text):
                target.set_field("type", HEDGE_CAP, Source.CUSTOMER_ANSWER.value, True)
    _answer_asked_fields(merged, text, asked or [], events)
    record_stone_count_change(merged, text)
    _note_size_candidates(merged, text, asked or [])
    _note_karat_candidates(merged, text, asked or [])
    _note_carat_candidates(merged, text, asked or [])
    _note_size_deferred(merged, text, asked or [])
    _note_carat_deferred(merged, text, asked or [])
    return ExtractionResult(spec=refresh(merged), method=method, events=events, accepts_suggestion=accepts)
