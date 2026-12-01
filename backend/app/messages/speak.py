"""Customer-facing wording: the LLM writes it, code supplies every number, templates are the safety net.

Every outgoing message goes through ``speak``. It builds the deterministic template text (the fallback), formats every
number as a slot, and asks app.llm.talk.compose for natural wording around those slots. If the model is off, down, or
breaks a rule (a digit of its own, an unknown placeholder, a missing total), the template text is sent instead.
"""
from __future__ import annotations

import re
from typing import Iterable

from app.llm.talk import Composed, compose
from app.numcheck.check import extract_numbers
from app.spec.schema import KARATS

from . import templates as T

MEANINGS = {
    **T.QUOTE_MEANINGS,
    "karat_options": "the list of gold karats the shop offers, as a ready-made phrase",
    "carat_options": "common centre-stone sizes in carat, as a ready-made phrase",
    "stone": "how to refer to the stone: a type word only once the customer confirmed it, otherwise 'centre stone'",
    "stone_name": "the stone type being checked with the customer (a word)",
    "count": "how many stones (a number)",
    "colour": "the metal colour (a word)",
    "karat_value": "the karat the customer mentioned (to confirm)",
    "size_value": "the size the customer mentioned (to confirm)",
    "size_options": "the sizes the customer was undecided between (a number or a number)",
    "carat_value": "the stone size in carat the customer mentioned (to confirm)",
    "piece": "the kind of piece (a word)",
    "budget": "the customer's budget in AED",
    "budget_text": "the customer's own budget including the currency, e.g. AED 5,000: use it to acknowledge their budget",
    "weight": "the customer's approximate target weight in grams",
    "rates_text": "the latest shop-recorded gold rates, one item per karat, in AED per gram; some items may say no rate is recorded",
    "suggested_carat": "the suggested centre-stone size in carat",
    "suggested_low": "the lowest estimated total in AED for the suggested size, VAT included",
    "suggested_high": "the highest estimated total in AED for the suggested size, VAT included",
}


def placeholders_of(name: str, lang: str = "en") -> set[str]:
    return set(re.findall(r"\{(\w+)\}", T.TEMPLATES[lang][name]))


def speak_many(ctx, parts: list[tuple[str, dict]], lang: str, *, purpose: str, facts: dict | None = None,
               customer_said: str | None = None, required: Iterable[str] | None = None,
               extra_slots: dict | None = None) -> Composed:
    """Several template parts said as ONE message (for example three questions in a single friendly paragraph)."""
    lang = lang if lang in T.TEMPLATES else "en"
    fallback = " ".join(T.render(name, lang, **vars) for name, vars in parts)
    draft = " ".join(T.TEMPLATES[lang][name] for name, _ in parts)  # same message with the {placeholders} left in
    slots: dict[str, str] = {}
    req: set[str] = set()
    for name, vars in parts:
        slots.update(T.format_vars(lang, **vars))
        req |= placeholders_of(name, lang)
    if required is not None:
        req = set(required)
    optional: set[str] = set()
    for k, v in T.format_vars(lang, **(extra_slots or {})).items():
        if k not in slots:  # offered, never required: lets the wording acknowledge the customer's own figures
            slots[k] = v
            optional.add(k)
    allowed = {n for text in slots.values() for n in extract_numbers(text)}
    if "karat_options" in slots:
        allowed |= {n for k in KARATS for n in (extract_numbers(str(k)))}
    meanings = {k: MEANINGS.get(k, k) for k in slots}
    return compose(ctx.llm, ctx.settings, purpose=purpose, lang=lang, fallback=fallback, slots=slots,
                   meanings=meanings, required=req & set(slots), facts=facts, customer_said=customer_said,
                   allowed_numbers=allowed, draft=draft, optional=optional)


def speak(ctx, name: str, lang: str, *, purpose: str | None = None, facts: dict | None = None,
          customer_said: str | None = None, required: Iterable[str] | None = None, **vars) -> Composed:
    return speak_many(ctx, [(name, vars)], lang, purpose=purpose or name.replace("_", " "), facts=facts,
                      customer_said=customer_said, required=required)
