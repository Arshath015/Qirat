"""What the customer is asking for, read from the words alone (no LLM), so it holds when the model is down or wrong.

Browsing is recognised by its grammar, not by a list of sentences: a request to SEE or HAVE (verb) + the shop's pieces (noun), in
either order, in chat spelling ("can u show me what designs u have") and in Gulf and standard Arabic. A request to see a price, a
rate, a quote, a size or the customer's own design is not browsing.
"""
from __future__ import annotations

import re

from app.spec import rules

_SLANG = {"u": "you", "ur": "your", "pls": "please", "plz": "please", "wanna": "want to", "gimme": "give me",
          "lemme": "let me", "sum": "some", "pics": "pictures", "pix": "pictures", "yr": "your", "ya": "you"}
_SLANG_RE = re.compile(r"(?<![\w.'’-])(" + "|".join(_SLANG) + r")(?![\w.'’-])")

_NOUN = (r"(?:designs?|collections?|catalog(?:ue)?s?|pieces?|options?|models?|styles?|samples?|range|stock|inventory|"
         r"items?|matches|pictures?|photos?|images?|visuals?|rings?|necklaces?|chains?|bracelets?|bangles?|earrings?|pendants?|jewell?ery|ones)")
_SEE = (r"(?:show(?:ing)?|see(?:ing)?|view(?:ing)?|browse|browsing|explore|exploring|check(?:ing)? out|look(?:ing)? "
        r"(?:at|through)|send|share|display|bring up|pull up|have a look at|take a look at)")
# words that make the thing asked for something other than the shop's pieces
_NOT_PIECES = re.compile(r"\b(?:price|prices|rate|rates|cost|costs|quote|quotes|estimate|total|summary|details?|size|sizes|order|"
                         r"preview|drawing|my|receipt|invoice|certificate|karats?)\b")
_NEGATED = re.compile(r"\b(?:don'?t|do not|no need to|not interested in|stop|without)\s+(?:\w+\s+){0,2}(?:show|see|send|brows)")

_PATTERNS = (
    # "what designs do you have", "what rings you got", "which options are available"
    rf"\b(?:what|which)\s+(?:\w+\s+){{0,3}}?{_NOUN}\s+(?:\w+\s+){{0,2}}?(?:do you|you|are|is|have you)\b",
    # "what do you have", "what have you got", "show me what you got"
    r"\bwhat\s+(?:else\s+)?(?:do\s+|have\s+|can\s+)?(?:you|i)\s+(?:\w+\s+){0,2}?(?:got|have|carry|offer|stock|see|choose from)\b"
    r"(?!\s+(?:in mind|to (?:know|do)|noted|recorded|so far))",
    r"\bwhat(?:'s| is| are)?\s+(?:available|in stock)\b",
    # "do you have anything", "got any designs", "you have anything ready?"
    rf"\b(?:you have|you got|have you got|got|any)\s+(?:anything|something)\b(?!\s+(?:cheaper than|in mind))",
    rf"\b(?:you have|you got|have you got|got)\s+(?:any\s+|some\s+)?(?:\w+\s+){{0,2}}?{_NOUN}\b",
    rf"\bany\s+(?:\w+\s+){{0,2}}?(?:designs?|collections?|options?|models?|samples?)\b",
    # "something ready made", "ready pieces", "in stock", "your collection"
    r"\b(?:in stock|ready[- ]made|ready to (?:buy|wear)|collections?|catalog(?:ue)?|showroom|inventory)\b",
    rf"\byour\s+(?:\w+\s+){{0,2}}?(?:designs|pieces|models|styles|range|rings|necklaces|bracelets|bangles|earrings|pendants)\b",
    # "let me look around", "just browsing"
    r"\b(?:just browsing|look(?:ing)? around|have a look around|let me (?:browse|look))\b",
    r"\b(?:pick|choose|select)\b.{0,40}\b(?:you (?:already )?have|in (?:your|the) (?:shop|store))\b",
    # asking for the pieces again, or to buy something that already exists
    r"\b(?:those|the)\s+(?:stock\s+)?options?\s+(?:again|one more time)\b",
    r"\b(?:nothing|none)\s+of\s+(?:these|those)\b.{0,40}\b(?:else|other|more)\b",
    r"\b(?:all|entire|full)\s+(?:of\s+)?(?:the\s+)?stock options?\b",
    r"\bwhat does that (?:even )?look like\b",
    r"\b(?:cheaper|better value)\b.{0,40}\b(?:buy|purchase)\b.{0,40}\balready (?:made|have)\b",
    r"\b(?:buy|purchase)\b.{0,30}\b(?:one|piece)\b.{0,30}\b(?:already have|already made)\b",
)
# verb ... noun: checked separately so the words between them can be inspected ("show me the price of the ring" is not browsing)
_SEE_NOUN = re.compile(rf"\b{_SEE}\b(?P<between>(?:\W+[\w'’-]+){{0,6}}?)\W+(?P<noun>{_NOUN})\b")
_SEE_SOME = re.compile(rf"\b{_SEE}\s+(?:me\s+|us\s+)?(?:some|something|anything|them|more|all)\b(?!\s+(?:of\s+)?(?:the\s+)?(?:price|rate|detail|quote))")

# Arabic, matched on folded text (أ->ا, ة->ه, ى->ي)
_AR_SEE = (r"(?:اعرض|عرض لي|تعرض|وريني|ورني|ورينا|توريني|تورني|فرجيني|فرجني|ارني|اريني|ترني|شوفني|اشوف|نشوف|ارى|اري(?![ء-ي])|اشاهد|"
           r"نشاهد|استعرض|اطلع علي)")
_AR_NOUN = (r"(?:تصاميم|تصميمات|التصاميم|تصاميمكم|موديلات|الموديلات|موديلاتكم|قطع|القطع|خواتم|الخواتم|خاتم|خيارات|الخيارات|"
            r"مجموع|تشكيل|معروض|مخزون|المخزون|عقود|اساور|اقراط|سلاسل|الموجود|المتوفر|ما عندكم|ما لديكم|اللي عندكم)")
_AR_PATTERNS = (
    rf"{_AR_SEE}[^.؟?!]{{0,40}}?{_AR_NOUN}",
    r"(?:ايش|وش|شو|ماذا|ما الذي|شنو|ايه)\s+(?:هي\s+)?(?:التصاميم\s+|الموديلات\s+)?(?:اللي\s+)?(?:في\s+)?(?:عندكم|لديكم|متوفر|موجود)",
    rf"(?:عندكم|لديكم|متوفر عندكم)[^.؟?!]{{0,25}}?{_AR_NOUN}",
    r"(?:المجموعه|مجموعتكم|مجموعاتكم|المجموعات|تشكيلتكم|القطع المتوفره|القطع الجاهزه|الجاهز)",
)
_AR_NOT_PIECES = re.compile(r"(?:سعر|اسعار|السعر|الاسعار|مقاس|ميزاني|عيار|تفاصيل)")


def normalise_chat(text: str) -> str:
    return _SLANG_RE.sub(lambda m: _SLANG[m.group(1)], rules.prepare(text or ""))


def wants_to_browse(text: str) -> bool:
    t = normalise_chat(text)
    if not t.strip() or _NEGATED.search(t):
        return False
    if re.search(r"\b(?:custom|bespoke)\b|مخصص|تفصيل", t) and not re.search(rf"\b{_SEE}\b|{_AR_SEE}", t):
        return False  # "custom made, but open to ready-made too" states a preference; it does not ask to see anything
    if any(re.search(p, t) for p in _PATTERNS):
        return True
    for m in _SEE_NOUN.finditer(t):
        if not _NOT_PIECES.search(m.group("between")):
            return True
    if _SEE_SOME.search(t):
        return True
    for p in _AR_PATTERNS:
        m = re.search(p, t)
        if m and not _AR_NOT_PIECES.search(m.group(0)):
            return True
    return False
