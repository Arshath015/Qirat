"""Deterministic English + Arabic rule extractor. Runs on every request (cheap, reproducible);
the LLM only fills what these rules leave empty.

Design ideas ported from SpecVision AI's offline extractor: only values literally present in the
text are returned (never invented), word-boundary matching for English, earliest mention wins.
"""
from __future__ import annotations

import re
from decimal import Decimal

from app.numcheck.check import normalise

from .schema import KARATS, SizeSpec, StoneSpec

_AR_FOLD = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ة": "ه", "ى": "ي", "ً": "", "ٌ": "", "ٍ": "",
                          "َ": "", "ُ": "", "ِ": "", "ّ": "", "ْ": ""})


def prepare(text: str) -> str:
    """Lowercase, Arabic digits -> ASCII, fold Arabic letter variants and diacritics."""
    return normalise(text).lower().translate(_AR_FOLD)


# value -> patterns. English patterns use word boundaries; Arabic patterns are plain substrings
# (already folded by ``prepare``).
PIECE_KEYWORDS = {
    "bangle": [r"\bbangles?\b", "اسوره", "غويشه"],
    "bracelet": [r"\bbracelets?\b", "سوار"],
    "pendant": [r"\bpendants?\b", "دلايه"],
    "earrings": [r"\bearrings?\b", r"\bstuds?\b", "اقراط", "حلق", "حلقان"],
    "necklace": [r"\bnecklaces?\b", r"\bchains?\b", "عقد", "قلاده", "سلسال"],
    "ring": [r"\brings?\b", "خاتم", "محبس", "دبله"],
}
METAL_KEYWORDS = {"gold": [r"\bgold\b", "ذهب"], "platinum": [r"\bplatinum\b", "بلاتين"],
                  "silver": [r"\bsilver\b", "فضه"]}
COLOUR_KEYWORDS = {"yellow": [r"\byellow\b", "اصفر"], "white": [r"\bwhite\b", "ابيض"],
                   "rose": [r"\brose\b", r"\bpink gold\b", "وردي", "روز"]}
STONE_KEYWORDS = {
    "diamond": [r"\bdiamonds?\b", "الماس"],
    "ruby": [r"\bruby\b", r"\brubies\b", "ياقوت احمر", "روبي"],
    "sapphire": [r"\bsapphires?\b", "ياقوت ازرق", "سفير"],
    "emerald": [r"\bemeralds?\b(?!\s*-?\s*cut)", "زمرد"],
    "pearl": [r"\bpearls?\b", "لؤلؤ"],
    "moissanite": [r"\bmoissanite\b", "موزانيت"],
    "topaz": [r"\btopaz\b", "توباز"],
    "amethyst": [r"\bamethyst\b", "جمشت"],
    "aquamarine": [r"\baquamarine\b", "زبرجد"],
}
NUMBER_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
                "nine": 9, "ten": 10, "twelve": 12}


def _earliest(text: str, mapping: dict[str, list[str]]) -> str | None:
    best: tuple[int, str] | None = None
    for value, pats in mapping.items():
        for p in pats:
            m = re.search(p, text)
            if m and (best is None or m.start() < best[0]):
                best = (m.start(), value)
    return best[1] if best else None


def extract_karat(t: str) -> int | None:
    for pat in (r"\b(\d{1,2})\s*(?:k|kt|karat|carat)\b", r"\bkarat\s*(\d{1,2})\b", r"عيار\s*(\d{1,2})", r"(\d{1,2})\s*قيراط\s*ذهب"):
        for m in re.finditer(pat, t):
            n = int(m.group(1))
            if n in KARATS:
                return n
    return None


def _num(s: str) -> Decimal | None:
    try:
        return Decimal(s.replace(",", ""))
    except Exception:
        return None


def extract_stones(t: str) -> list[StoneSpec]:
    stone = _earliest(t, STONE_KEYWORDS)
    if stone is None:
        return []
    carat: Decimal | None = None
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s*-?\s*(?:carat|cts?|قيراط)\b(\s*gold|\s*ذهب)?", t):
        val = _num(m.group(1))
        if val is None or (m.group(2) and val == val.to_integral() and int(val) in KARATS):  # "18 carat gold" is a karat
            continue
        if val == val.to_integral() and int(val) in KARATS and val >= 9 and not re.search(r"stone|diamond|الماس", t[m.end():m.end() + 12]):
            continue
        carat = val
        break
    stones = [StoneSpec(type=stone, count=1, carat_each=carat, role="center")]
    m = re.search(r"(\d+|" + "|".join(NUMBER_WORDS) + r")\s+(?:small\s+|tiny\s+)?(?:side|accent)\s+(?:stones?|diamonds?)", t)
    if m:
        n = int(m.group(1)) if m.group(1).isdigit() else NUMBER_WORDS[m.group(1)]
        stones.append(StoneSpec(type=stone, count=n, role="side"))
    return stones


def extract_size(t: str, piece: str | None) -> SizeSpec | None:
    m = re.search(r"(?:\bsize\b|مقاس|قياس)\s*(?:is|of|:)?\s*(\d+(?:\.\d+)?)", t)
    if m and piece in (None, "ring"):
        return SizeSpec(kind="ring_size_ae", number=Decimal(m.group(1)))
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:cm|سم)\b", t)
    if m:
        return SizeSpec(kind="length_cm", number=Decimal(m.group(1)))
    return None


_BUDGET_CUE = r"(?:under|below|less than|up to|maximum|max|budget(?: of| is)?|within|around|about|اقل من|حتي|ميزانيتي|ميزانيه|بحدود|لا تزيد عن)"
_CUR = r"(?:aed|dhs?|dirhams?|درهم)"


def extract_budget(t: str) -> Decimal | None:
    m = re.search(_BUDGET_CUE + rf"\s*(?:{_CUR}\s*)?(\d[\d,]*(?:\.\d+)?)", t)
    return _num(m.group(1)) if m else None


_SMALLER, _LARGER = "smaller|small|smallest|lighter|petite|slim", "bigger|larger|big|large|heavier"
_AR_SMALLER, _AR_LARGER = "اصغر|صغير|اخف", "اكبر|كبير|اضخم"


def extract_centre_stone_change(t: str) -> str | None:
    """'make the centre stone a bit smaller' -> 'smaller' (also bigger/larger, and Arabic)."""
    stone = r"(?:centre|center|main|middle|central|solitaire)\s+(?:stone|diamond|gem)"
    for pat, small, large in ((rf"{stone}[^.,]{{0,30}}?\b({_SMALLER}|{_LARGER})\b", _SMALLER, _LARGER),
                              (rf"\b({_SMALLER}|{_LARGER})\b[^.,]{{0,20}}?{stone}", _SMALLER, _LARGER),
                              (rf"(?:الحجر|الفص|الماسه|الالماس)[^.,]{{0,30}}?({_AR_SMALLER}|{_AR_LARGER})", _AR_SMALLER, _AR_LARGER)):
        m = re.search(pat, t)
        if m:
            return "smaller" if re.fullmatch(small, m.group(1)) else "larger"
    return None


_YES = r"(yes|yeah|yep|yup|ok|okay|sure|fine|alright|sounds good|go ahead|that works|perfect|good|please|do it|نعم|ايوه|تمام|موافق|اوك|ماشي|حسنا|طيب|اكيد)"


def is_affirmative(text: str) -> bool:
    """A short 'yes' to a suggestion (English or Arabic). A 'no' anywhere in the first words cancels it."""
    t = prepare(text).strip(" .!,؟?")
    if re.search(r"\b(no|not|don'?t|dont|nope|instead|rather)\b|^لا\b", t[:40]):
        return False
    return bool(re.match(rf"^{_YES}\b", t))


def extract_rules(text: str) -> dict:
    t = prepare(text)
    piece = _earliest(t, PIECE_KEYWORDS)
    return {
        "piece_type": piece,
        "metal": _earliest(t, METAL_KEYWORDS),
        "karat": extract_karat(t),
        "colour": _earliest(t, COLOUR_KEYWORDS),
        "stones": extract_stones(t),
        "size": extract_size(t, piece),
        "budget_aed": extract_budget(t),
        "centre_stone_change": extract_centre_stone_change(t),
    }


def parse_answer(field: str, text: str, piece_type: str | None = None):
    """Interpret a short reply to a direct question about ``field``. A bare number is enough."""
    t = prepare(text).strip()
    bare = re.fullmatch(r"(?:size\s*|مقاس\s*|عيار\s*)?(\d+(?:\.\d+)?)\s*(k|kt|karat|cm|سم)?", t)
    if field == "karat":
        n = extract_karat(t) or (int(bare.group(1)) if bare and bare.group(1).isdigit() and int(bare.group(1)) in KARATS else None)
        return n
    if field == "size":
        s = extract_size(t, piece_type)
        if s:
            return s
        if bare:
            kind = "ring_size_ae" if piece_type in (None, "ring") else "length_cm"
            return SizeSpec(kind=kind, number=Decimal(bare.group(1)))
        return None
    if field == "colour":
        return _earliest(t, COLOUR_KEYWORDS)
    if field == "piece_type":
        return _earliest(t, PIECE_KEYWORDS)
    if field == "budget_aed":
        b = extract_budget(t)
        if b is not None:
            return b
        return _num(bare.group(1)) if bare else None
    if field == "stone_type":
        return _earliest(t, STONE_KEYWORDS)
    if field == "stone_carat":
        m = re.search(r"(\d+(?:\.\d+)?)", t)
        return Decimal(m.group(1)) if m else None
    return None
