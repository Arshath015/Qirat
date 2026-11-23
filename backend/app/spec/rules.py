"""Deterministic English + Arabic rule extractor. Runs on every request (cheap, reproducible);
the LLM only fills what these rules leave empty.

Design ideas ported from SpecVision AI's offline extractor: only values literally present in the
text are returned (never invented), word-boundary matching for English, earliest mention wins.
"""
from __future__ import annotations

import re
from decimal import Decimal

from app.numcheck.check import normalise

from . import sizing
from .schema import KARATS, SizeSpec, StoneSpec

BANGLE_MIN, BANGLE_MAX = Decimal('1.8'), Decimal('3.6')  # inches of inside diameter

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
    "diamond": [r"\bdiamonds?\b", "الماس", "(?<![ء-ي])ماس(?![ء-ي])"],
    "ruby": [r"\bruby\b", r"\brubies\b", "ياقوت احمر", "روبي", r"ياقوت(?!\s*(ازرق|احمر))"],  # a bare ياقوت is a ruby
    "sapphire": [r"\bsapphires?\b", "ياقوت ازرق", "سفير", "صفير", "سفاير"],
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


_KARAT_CUES = (r"\b(\d{1,2})\s*(?:k|kt|karat|carat)\b", r"\bkarat\s*(\d{1,2})\b", r"عيار\s*(\d{1,2})", r"(\d{1,2})\s*قيراط\s*ذهب")


def _cued_karats(t: str) -> list[int]:
    out: list[int] = []
    for pat in _KARAT_CUES:
        for m in re.finditer(pat, t):
            n = int(m.group(1))
            if n in KARATS and n not in out:
                out.append(n)
    return out


def extract_karat_alternatives(t: str, bare: bool = False) -> list[int]:
    """Two or more karats offered as a choice ("18 or 21", "18K or 21K"): the customer has not chosen. ``bare`` also counts plain
    numbers (only safe when the customer is answering a karat question)."""
    if not re.search(r"\bor\b|او|/", t):
        return []
    found = _cued_karats(t)
    if bare:
        for n in (int(x) for x in re.findall(r"(?<![\d.])(\d{1,2})(?![\d.])", t)):
            if n in KARATS and n not in found:
                found.append(n)
    return found if len(found) >= 2 else []


_BOTH = re.compile(r"\bboth\b|\beach\b|\ball (?:of )?(?:them|the|options)\b|\bcompare\b|\beither\b|\bany (?:one|of)\b|الاثنين|الاثنان|كلاهما|كليهما|كل")


def wants_both(t: str) -> bool:
    """'give me both', 'either is fine', 'compare them': the customer wants every option they named."""
    return bool(_BOTH.search(t))


def extract_karat_pair(t: str) -> list[int]:
    """Two karats asked for together: '9K and 18K', '9k + 18k'. (An 'or' is only a candidate pair, see extract_karat_alternatives.)"""
    found = _cued_karats(t)
    return found if len(found) == 2 and re.search(r"\band\b|&|\+|\bplus\b|و", t) else []


_CHANGE_TO = re.compile(r"\b(?:into|make it|made it|change(?:d)?(?: it)?(?: to)?|switch(?:ed)?|convert|instead|rather|but|can we make|can you make|could you make)\b")


def extract_karat_target(t: str) -> int | None:
    """'it is 18k, can we make it into 22k': two karats named, the one being asked for is the LAST (after into / make it / instead)."""
    hits = sorted((m.start(), int(m.group(1))) for pat in _KARAT_CUES for m in re.finditer(pat, t) if int(m.group(1)) in KARATS)
    values = list(dict.fromkeys(n for _pos, n in hits))
    if len(values) >= 2 and _CHANGE_TO.search(t):
        return hits[-1][1]
    return None


_ENGRAVE = re.compile(r"engrav\w*\b\s*(?:of|with|saying|reading|that says|the|my|name|word|words|text|letters|initials|:|-)*\s*[\"'“”]?([^.,;!?\"'“”]{1,40})", re.I)
_ENGRAVE_FILLER = re.compile(r"^(?:of |with |saying |reading |the |my |name |word |words |text |letters |initials |: |- )+", re.I)


def extract_engraving(text: str) -> str | None:
    """'with engraving of my name Sara', 'engrave "A + M"': the engraving text in the customer's own characters, or None when no
    engraving was mentioned. Asked for without any text ('I want an engraving') it is '(text to be confirmed)'."""
    if not re.search(r"engrav", text or "", re.I):
        return None
    hit = _ENGRAVE.search(text)
    raw = (hit.group(1) if hit else "").strip()
    raw = re.split(r"\s+(?:and|but|please|on|in|with|for)\b", raw, maxsplit=1)[0].strip()
    raw = _ENGRAVE_FILLER.sub("", raw).strip(" .\"'“”")
    return raw or "(text to be confirmed)"


def extract_karat(t: str) -> int | None:
    found = _cued_karats(t)
    if len(found) >= 2 and (extract_karat_alternatives(t) or extract_karat_pair(t)):
        return None  # "18K or 21K" is not an answer: nothing is picked for the customer
    if len(found) >= 2:
        target = extract_karat_target(t)
        if target is not None:
            return target
    return found[0] if found else None


def _num(s: str) -> Decimal | None:
    try:
        return Decimal(s.replace(",", ""))
    except Exception:
        return None


_COUNT = r"(" + r"\d+|" + "|".join(NUMBER_WORDS) + r")"
_SIDE_EN = re.compile(_COUNT + r"\s+(?:small\s+|tiny\s+)?(?:(?:side|accent)\s+)?(?:stones?|diamonds?|gems?|rubies|sapphires?|emeralds?|pearls?)")
_SIDE_AR = re.compile(r"(\d+)\s*(?:فصوص|فص|احجار|حجر)")


def extract_stones(t: str) -> list[StoneSpec]:
    """The centre stone (with its carat, if said) and/or a group of side stones. A request that only talks about N stones
    ("3 stones instead of the photo's") has side stones and NO centre stone: none is invented."""
    side_n, side_span = None, ""
    m = _SIDE_EN.search(t) or _SIDE_AR.search(t)
    if m:
        raw = m.group(1)
        n = int(raw) if raw.isdigit() else NUMBER_WORDS[raw]
        if n >= 2:  # one stone is the centre stone
            side_n, side_span = n, t[m.start():m.end()]
            t = (t[:m.start()] + " " + t[m.end():]).strip()
    stone = _earliest(t, STONE_KEYWORDS)
    stones: list[StoneSpec] = []
    if stone is not None:
        carat: Decimal | None = None
        for mm in re.finditer(r"(\d+(?:\.\d+)?)\s*-?\s*(?:carat|cts?|قيراط)\b(\s*gold|\s*ذهب)?", t):
            val = _num(mm.group(1))
            if val is None or (mm.group(2) and val == val.to_integral() and int(val) in KARATS):  # "18 carat gold" is a karat
                continue
            if val == val.to_integral() and int(val) in KARATS and val >= 9 and not re.search(r"stone|diamond|الماس", t[mm.end():mm.end() + 12]):
                continue
            carat = val
            break
        stones.append(StoneSpec(type=stone, count=1, carat_each=carat, role="center"))
    if side_n:
        side_type = _earliest(side_span, STONE_KEYWORDS) or stone or "unknown"
        stones.append(StoneSpec(type=side_type, count=side_n, role="side"))
    return stones


_ALT = re.compile(r"(\d+(?:\.\d+)?)\s*(?:or|/|او)\s*(\d+(?:\.\d+)?)")


def has_alternatives(t: str) -> bool:
    """'6 or 7': two candidate numbers. The customer has not chosen, so nothing may be picked for them."""
    return bool(_ALT.search(t))


_SIZE_ALT = re.compile(r"(\d+(?:\.\d+)?)\s*(?:or|/|او|to|-)\s*(\d+(?:\.\d+)?)")


def extract_size_alternatives(t: str) -> list[Decimal]:
    """The sizes in "somewhere around 6 or 7" (two or more distinct candidates), or [] when the customer named one or none."""
    out: list[Decimal] = []
    for m in _SIZE_ALT.finditer(t):
        for g in m.groups():
            n = Decimal(g)
            if Decimal(1) <= n <= Decimal(40) and n not in out:
                out.append(n)
    return out if len(out) >= 2 else []


_SIZE_LATER = re.compile(
    r"don'?t know|do not know|dont know|not sure|no idea|unsure|haven'?t measured|never measured|later|try (?:it |them )?on|"
    r"in (?:the )?(?:store|shop)|visit (?:the )?(?:store|shop)|come (?:in|to the (?:store|shop))|decide (?:it )?(?:then|after)|"
    r"لا اعرف|ما اعرف|مش عارف|مو متاكد|لست متاكد|لاحقا|بعدين|في المحل|اجرب|اقيس")


_DETAIL_LATER = re.compile(
    r"\bidk\b|don'?t know|do not know|dont know|not sure|no idea|unsure|you decide|up to you|"
    r"(?:just |exactly |same )?(?:like|as|same as) (?:the |this |that |in the )?(?:image|photo|picture|pic|reference|one i sent|one in)|"
    r"as (?:in|shown in|per) (?:the )?(?:image|photo|picture)|the same as (?:the )?(?:image|photo|picture)|"
    r"لا اعرف|ما اعرف|مش عارف|مثل الصورة|زي الصورة|نفس الصورة")


def wants_detail_later(t: str) -> bool:
    """'idk, I want just like the image': the customer cannot say a stone's size and points at the photo."""
    return bool(_DETAIL_LATER.search(t))


def wants_size_later(t: str) -> bool:
    """'I don't know my size', 'I'll try it on in the shop', 'see the size later': the size is left for the jeweller."""
    return bool(_SIZE_LATER.search(t))


def extract_size(t: str, piece: str | None) -> SizeSpec | None:
    # allow hedge words between the cue and the number ("my size is maybe 7"); two candidates ("6 or 7") are not an answer
    m = re.search(r"(?:\bsize\b|مقاس|قياس)[^\d.]{0,30}?(\d+(?:\.\d+)?)(\s*(?:or|/|او)\s*\d)?", t)
    if m and m.group(2):
        return None
    mm = re.search(r"(\d+(?:\.\d+)?)\s*(?:mm|ملم|مم)(?!\w)", t)  # a measurement taken at home: the diameter or the way round
    if mm and piece in (None, "ring"):
        us = sizing.ring_number_from_mm(Decimal(mm.group(1)))
        return SizeSpec(kind="ring_size_ae", number=us) if us is not None else None  # "30 mm" is neither a diameter nor a way round
    if mm and piece == "bangle":
        inch = sizing.bangle_inches_from_mm(Decimal(mm.group(1)))
        if inch is not None:
            return SizeSpec(kind="bangle_in", number=inch)
    if piece == "bangle":
        bi = re.search(r"(\d(?:\.\d+)?)\s*(?:inch(?:es)?|in\b|\")", t) or (m if m and Decimal(m.group(1)) <= Decimal("3.6") else None)
        if bi and BANGLE_MIN <= Decimal(bi.group(1)) <= BANGLE_MAX:
            return SizeSpec(kind="bangle_in", number=Decimal(bi.group(1)))
    if m and piece in (None, "ring"):
        return SizeSpec(kind="ring_size_ae", number=Decimal(m.group(1)))
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:cm|سم)\b", t)
    if m:
        return SizeSpec(kind="length_cm", number=Decimal(m.group(1)))
    return None


_BUDGET_WORDS = (r"(?:under|below|less than|up to|upto|maximum|max|budget(?: of| is)?|within|at most|"
                 r"اقل من|حتي|ميزانيتي|ميزانيه|بحدود|لا تزيد عن)")
_CUR = r"(?:\b(?:aed|dhs?|dirhams?)\b|درهم)"
_AMOUNT = r"(\d[\d,]*(?:\.\d+)?)\s*(k\b)?"
MIN_PLAUSIBLE_BUDGET = Decimal(100)  # without a currency, anything smaller is a size or a count, not a budget


def has_money_signal(t: str) -> bool:
    """A currency or an explicit budget word is present. 'around 6 or 7' has neither, so it is not about money."""
    return bool(re.search(_CUR, t) or re.search(_BUDGET_WORDS, t))


def _scaled(m: "re.Match[str]") -> Decimal | None:
    v = _num(m.group(1))
    return v * 1000 if v is not None and m.group(2) else v


def extract_budget(t: str) -> Decimal | None:
    """A budget needs a money signal next to the number. "around" and "about" are NOT signals: 'somewhere around 6 or 7'
    (a ring size) once became a budget of AED 6."""
    for pat in (rf"{_CUR}\s*{_AMOUNT}", rf"{_AMOUNT}\s*{_CUR}"):  # "around AED 5,000", "5000 dirhams", "aed 5k"
        m = re.search(pat, t)
        if m:
            return _scaled(m)
    m = re.search(_BUDGET_WORDS + r"[^\d\n]{0,12}?" + _AMOUNT, t)  # "budget 6000", "under 6,000", "up to 7k"
    if m:
        v = _scaled(m)
        return v if v is not None and v >= MIN_PLAUSIBLE_BUDGET else None
    return None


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


def has_more_than_yes(text: str) -> bool:
    """True when a message that starts with a yes also says something else ("نعم، ألماس", "yes diamonds")."""
    t = prepare(text).strip(" .!,؟?،")
    rest = re.sub(rf"^{_YES}\b[\s,.!؟?،]*", "", t)
    return len(re.sub(r"[^\w]", "", rest)) >= 2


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


_UNIT_OR_CUE_WORDS = {"carat", "carats", "ct", "cts", "karat", "karats", "k", "kt", "aed", "dh", "dhs", "dirham", "dirhams", "budget",
                      "gram", "grams", "g", "mm", "cm", "inch", "inches", "stone", "stones", "diamond", "diamonds",
                      "قيراط", "عيار", "درهم", "سم", "ملم", "او"}


class _LoneNumber:
    """Stands in for a regex match: group(1) is the number, group(2) the unit (none)."""
    def __init__(self, number: str):
        self._n = number

    def group(self, i: int):
        return self._n if i == 1 else None


def _lone_number(core: str):
    """'6 iguess', 'its 6 haha', '6 or so?': exactly ONE number and only a few harmless words around it is still an answer. Words that
    name a unit or another quantity (carat, karat, AED, budget...) or a second number make it something else, so it is not taken."""
    nums = re.findall(r"\d+(?:\.\d+)?", core)
    words = re.findall(r"[^\W\d_]+", core)
    if len(nums) != 1 or len(words) > 4 or any(w.lower() in _UNIT_OR_CUE_WORDS for w in words):
        return None
    return _LoneNumber(nums[0])


_UNITS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
          "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18,
          "nineteen": 19}
_TENS = {"twenty": 20, "thirty": 30, "forty": 40}


def spoken_numbers(t: str) -> str:
    """'six' -> '6', 'twenty two' -> '22', 'one carat' -> '1 carat', for the short answer to a numeric question."""
    def two(m):
        return str(_TENS[m.group(1)] + (_UNITS[m.group(2)] if m.group(2) else 0))
    t = re.sub(r"\b(twenty|thirty|forty)(?:[ -](one|two|three|four|five|six|seven|eight|nine))?\b", two, t)
    has_digit = bool(re.search(r"\d", t))  # "the 22 one": "one" is a pronoun there, not another number
    return re.sub(r"\b(" + "|".join(_UNITS) + r")\b",
                  lambda m: m.group(0) if has_digit and m.group(1) == "one" else str(_UNITS[m.group(1)]), t)


_COLOUR_SYNONYMS = {"yellow": r"\b(?:golden|classic|traditional|regular|normal|plain|usual)\b", "rose": r"\b(?:pink|rosy|rose-?gold)\b",
                    "white": r"\b(?:silver(?:y)?|platinum-?look)\b"}


def colour_answer(t: str):
    """A gold colour from a short reply: the keyword, a common synonym ('pink' = rose, 'golden' = yellow), or a typo ('yello')."""
    hit = _earliest(t, COLOUR_KEYWORDS)
    if hit:
        return hit
    for colour, pat in _COLOUR_SYNONYMS.items():
        if re.search(pat, t):
            return colour
    import difflib
    for w in re.findall(r"[a-z]{4,}", t):
        close = difflib.get_close_matches(w, ["yellow", "white", "rose"], n=1, cutoff=0.8)
        if close:
            return close[0]
    return None


_RELATIVE_CARAT = ((r"\b(?:small|tiny|little|petite|mini|smaller)\b", Decimal("0.25")), (r"\b(?:big|large|huge|bigger|larger|chunky)\b", Decimal("1")))


def parse_answer(field: str, text: str, piece_type: str | None = None, strict: bool = False):
    """Interpret a short reply to a direct question about ``field``. A bare number is enough, unless ``strict``:
    with several numeric questions open at once a bare number could answer any of them, so only a cued value counts."""
    t = prepare(text).strip()
    if field in ("size", "karat", "stone_carat", "side_stone_carat", "budget_aed"):
        t = spoken_numbers(t)
    if has_alternatives(t) and field in ("size", "karat", "stone_carat"):
        return None  # "6 or 7": the customer has not chosen
    if field == "karat" and extract_karat_alternatives(t, bare=True):
        return None  # "18K or 21", "18 or 21K": two karats, still no choice
    # a hedged answer is still an answer ("maybe 7", "7 i think?", "around 7"): read the value, the caller caps its confidence
    core = re.sub(r"\s+", " ", _HEDGE_WORDS.sub(" ", t)).strip(" .,!?؟،")
    bare = re.fullmatch(r"(?:size\s*|مقاس\s*|عيار\s*)?(\d+(?:\.\d+)?)\s*(k|kt|karat|cm|سم)?", core)
    if not bare:
        bare = _lone_number(core)
    unit = bare.group(2) if bare else None
    if field == "karat":
        n = extract_karat(t)
        if n:
            return n
        ct = re.search(r"(?<![\d.])(\d{1,2})\s*(?:ct|carat)s?\b", t)  # "18ct", "18 carat gold": the karat, said the carat way
        if ct and int(ct.group(1)) in KARATS and not re.search(r"diamond|stone|ruby|emerald|sapphire", t):
            return int(ct.group(1))
        # a bare number is a karat only if it is one (18, 22, ...) and not a length; strict mode wants "k" or "عيار" too
        if bare and bare.group(1).isdigit() and int(bare.group(1)) in KARATS and unit in (None, "k", "kt", "karat"):
            if not strict or unit or core.startswith("عيار"):
                return int(bare.group(1))
        return None
    if field == "size":
        s = extract_size(t, piece_type)  # a cued size ("size is maybe 7") or a length in cm
        if s:
            return s
        if bare and not strict and unit in (None, "cm", "سم"):
            n = Decimal(bare.group(1))
            if piece_type == "bangle" and BANGLE_MIN <= n <= BANGLE_MAX and unit is None:
                return SizeSpec(kind="bangle_in", number=n)  # "2.6": bangles are sized in inches
            kind = "ring_size_ae" if piece_type in (None, "ring") else "length_cm"
            return SizeSpec(kind=kind, number=n)
        return None
    if field == "colour":
        return colour_answer(t)
    if field == "piece_type":
        return _earliest(t, PIECE_KEYWORDS)
    if field == "budget_aed":
        b = extract_budget(t)
        if b is not None:
            return b
        # a bare "5000" IS an answer when the question asked was the budget question (this function is only called with the
        # field that was asked); it is never read into a budget from a size/karat answer, which go through other fields
        v = _num(bare.group(1)) if bare else None
        return v if v is not None and v >= MIN_PLAUSIBLE_BUDGET else None
    if field in ("stone_type", "side_stone_type"):
        return _earliest(t, STONE_KEYWORDS)
    if field in ("stone_carat", "side_stone_carat"):
        if strict and not re.search(r"carat|\bcts?\b|قيراط|half|quarter|نصف|ربع", t):
            return None  # a bare number could be a karat or a size
        said = prepare(text)  # before "one" became 1: "small one" is a size in words, not one carat
        if not re.search(r"\d", said):
            for pat, val in _RELATIVE_CARAT:
                if re.search(pat, said):
                    return val
        v = extract_carat_answer(t)
        if v is None:
            for pat, val in _RELATIVE_CARAT:  # "small one", "a big one": a size in words, offered back as a guess to confirm
                if re.search(pat, t):
                    return val
        return v
    return None


_HEDGE_WORDS = re.compile(
    r"\b(?:maybe|perhaps|probably|possibly|i think|i guess|i believe|i suppose|around|about|roughly|approximately|somewhere|"
    r"like|ish|hmm+|well|ok|okay|so|then|just|no|nope|yes|yeah|yep|actually|sorry|it is|it's|its)\b|"
    r"يمكن|ممكن|احتمال|اظن|اعتقد|تقريبا|حوالي|حدود", re.I)
_FRACTIONS = (  # word amounts a customer gives for a stone: "half a carat", "a quarter"
    (r"\b(?:three quarters?|three-quarters?)\b|ثلاثه ارباع", Decimal("0.75")),
    (r"\b(?:half|1/2)\b|نصف", Decimal("0.5")),
    (r"\b(?:quarter|1/4)\b|ربع", Decimal("0.25")),
)


def extract_carat_answer(t: str) -> Decimal | None:
    """A stone size from a short answer: '0.5', '.5 ct', 'half a carat', 'نصف قيراط'. Two candidates are not an answer."""
    if has_alternatives(t):
        return None
    for pat, val in _FRACTIONS:
        if re.search(pat, t):
            return val
    m = re.search(r"(?<![\d.])(\d*\.?\d+)", t)
    return Decimal(m.group(1)) if m else None
