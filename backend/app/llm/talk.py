"""LLM-written customer messages, with the numbers rule intact.

The model writes the wording; it is never allowed to write a number. It is given named placeholders for every number
or id it may refer to ("{total}", "{suggested_carat}") and code fills them in afterwards. Before anything is used the text
is validated, and if any check fails the deterministic template is used instead:

  * no digit of any script, no number word ("five", "ألف"), no currency amount in the model's own words;
  * only placeholders that were offered; every REQUIRED placeholder present (e.g. the quote total);
  * short, no links, no markdown;
  * after filling, the final text passes the number check against the numbers that were offered.

So a customer can never receive a number that code did not produce, whatever the model says.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Iterable

from app.config import Settings
from app.numcheck.check import check_text

from .base import LLMProvider, LLMProviderError

LANG_NAME = {"en": "English", "ar": "Arabic"}
_DIGIT = re.compile(r"[0-9٠-٩۰-۹]")
_PLACEHOLDER = re.compile(r"\{(\w+)\}")
_EN_NUMBER_WORDS = re.compile(
    r"\b(zero|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|"
    r"seventeen|eighteen|nineteen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|million|"
    r"half|dozen|twice|double|triple)\b", re.I)
_AR_NUMBER_WORDS = re.compile(
    r"(?<![ء-ي])(?:و|ب|ل|ال)?(صفر|واحد|واحدة|اثنان|اثنين|اثنتان|ثلاثة|ثلاث|اربعة|أربعة|اربع|أربع|خمسة|خمس|ستة|ست|سبعة|سبع|"
    r"ثمانية|ثمان|تسعة|تسع|عشرة|عشر|عشرون|ثلاثون|اربعون|أربعون|خمسون|مئة|مائة|مئتان|ألف|الف|ألفين|مليون|نصف)(?![ء-ي])")
_BAD = re.compile(r"(https?://|www\.|@\w|\*\*|`|<[a-z/])", re.I)

SYSTEM = (
    "You are the customer-service assistant of a jewellery shop in Dubai, chatting with a customer. You will be given a DRAFT "
    "message that the shop must send. Rewrite it so it reads like a warm, natural, professional human reply to what the "
    "customer just said, in {language}: briefly acknowledge what they asked for when it is relevant (their piece, a smaller "
    "stone, their budget), then continue with the draft's content in your own words. Do NOT copy the draft word for word: rephrase "
    "it the way a friendly, expert shop assistant would say it out loud. Open with a short acknowledgement ONLY when it adds "
    "something (the first reply, or a new detail the customer just gave); otherwise go straight to the point. Never begin with "
    "'Thank you for ...' ('Thank you for reaching out', 'for sharing', 'for your interest', 'for your patience'): vary how you "
    "start, and keep it brief. Never sound like a form or a template. No emojis, not salesy, no filler. "
    "STRICT RULES: (1) Keep EXACTLY the same information, the same questions and the same meaning as the draft: do not add, "
    "drop or change any fact, question or offer, and do not ask anything the draft does not ask. You may briefly acknowledge "
    "the customer's stated reaction or preference, but phrase it as their perspective; never claim you independently verified it. "
    "(2) Keep every {{placeholder}} "
    "from the draft exactly as written, in curly braces. Never write any number, digit, amount or number word yourself. You MAY "
    "use a placeholder listed under optional to acknowledge something the customer told us, such as their own budget. "
    "(3) At most three short sentences. (4) Do not invent prices, discounts, delivery times or promises. (5) A figure listed under " "optional is the CUSTOMER'S OWN number (their budget): never call it a price, a cost or the price of any piece. "
    'Reply with ONLY JSON: {{"text": "<the rewritten message>"}}.'
)


@dataclass
class Composed:
    text: str
    by: str  # "llm" | "template"
    why: str | None = None  # why the template was used instead of the model


def number_words_in(text: str) -> bool:
    return bool(_EN_NUMBER_WORDS.search(text) or _AR_NUMBER_WORDS.search(text))


def question_count(text: str) -> int:
    return text.count("?") + text.count("؟")


def validate_generated(text: str, offered: set[str], required: set[str], draft: str | None = None) -> str | None:
    """Return a reason the text is unusable, or None when it is acceptable."""
    if not text or not text.strip():
        return "empty"
    if len(text) > 700:
        return "too long"
    if draft is not None:
        if question_count(text) < question_count(draft):
            return "dropped a question from the draft"
        if question_count(text) > question_count(draft):
            return "asked something the draft does not ask"
        if len(text) > 2.5 * len(draft) + 80:
            return "much longer than the draft"
    if _DIGIT.search(text):
        return "contains a digit"
    if number_words_in(text):
        return "contains a number word"
    if _BAD.search(text):
        return "contains a link or markup"
    found = set(_PLACEHOLDER.findall(text))
    if found - offered:
        return f"unknown placeholder {sorted(found - offered)}"
    if required - found:
        return f"missing required placeholder {sorted(required - found)}"
    if re.search(r"\{[^}]*\}", _PLACEHOLDER.sub("", text)):
        return "malformed placeholder"
    return None


def fill(text: str, slots: dict[str, str]) -> str:
    return _PLACEHOLDER.sub(lambda m: slots[m.group(1)], text).strip()


def compose(llm: LLMProvider | None, settings: Settings, *, purpose: str, lang: str, fallback: str,
            slots: dict[str, str], meanings: dict[str, str], required: Iterable[str] = (),
            facts: dict | None = None, customer_said: str | None = None,
            allowed_numbers: Iterable[Decimal] = (), draft: str | None = None,
            optional: Iterable[str] = ()) -> Composed:
    """Ask the model for wording; validate; fill placeholders; or fall back to ``fallback`` (already filled)."""
    if llm is None or not settings.llm_talk:
        return Composed(fallback, "template", "LLM replies are off")
    required = set(required)
    user = json.dumps({
        "purpose": purpose,
        "draft": draft if draft is not None else fallback,
        "customer_said": (customer_said or "")[:400],
        "facts": facts or {},
        "placeholders_you_may_use": meanings,
        "must_include": sorted(required),
        "optional": sorted(set(optional)),
    }, ensure_ascii=False)
    system = SYSTEM.format(language=LANG_NAME.get(lang, "English"))
    reason = "no attempt"
    text = ""
    for attempt in (1, 2):
        prompt = user if attempt == 1 else (
            f"{user}\n\nYour previous text was rejected because it {reason}. Rewrite it following the rules exactly: no digits "
            "or number words of your own, only the placeholders given, the same questions as the draft.")
        try:
            model = settings.llm_primary_model if attempt == 1 else settings.llm_fallback_model
            raw = llm.generate_json(system, prompt, model=model, temperature=0.5 if attempt == 1 else 0.2)
            text = str(json.loads(re.sub(r"^```(?:json)?|```$", "", raw.strip()).strip())["text"])
        except (LLMProviderError, json.JSONDecodeError, KeyError, TypeError, ValueError) as e:
            reason = f"unusable response ({e.__class__.__name__})"
            if attempt == 2:
                return Composed(fallback, "template", f"LLM unusable ({e.__class__.__name__})")
            continue
        reason = validate_generated(text, set(slots), required, draft) or ""
        if not reason:
            break
    if reason:
        return Composed(fallback, "template", f"LLM text rejected: {reason}")
    final = fill(text, slots)
    # last line of defence: every number that is in the final text must be one we supplied
    offered_numbers = {Decimal(n) for n in allowed_numbers}
    if not check_text(final, offered_numbers).ok:
        return Composed(fallback, "template", "LLM text failed the number check")
    return Composed(final, "llm")
