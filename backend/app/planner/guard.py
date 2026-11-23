"""Out-of-scope and unclear customer messages.

The customer does not know how the assistant works. When they ask for something it cannot do (delivery, discounts, repairs, ...),
ask for a person, or write something that cannot be read as an answer, the assistant says so in one short line and gives them
choices to tap, instead of repeating itself or going silent. Pure rules (no LLM), so it behaves the same offline.

    classify(text)  -> "human" | "unsupported" | None      (judged on the words alone, before the message is read as an answer)
    unclear streak  -> counted by the planner: after UNCLEAR_LIMIT in a row the jeweller is asked to follow up
"""
from __future__ import annotations

import re

from app.spec import rules

UNCLEAR_LIMIT = 3

# They want a person.
_HUMAN = re.compile(
    r"\b(?:talk|speak|chat|connect|call|contact)\b[^.?!]*\b(?:human|person|someone|somebody|jeweller|jeweler|agent|staff|owner|manager|"
    r"representative|real)\b|\b(?:human|real person|live agent|customer service|call me|phone me)\b"
    r"|الصائغ|موظف|شخص حقيقي|كلموني|اتصلوا|اتصل بي")
# Things this assistant does not do (it quotes custom jewellery and shows stock pieces).
_UNSUPPORTED = re.compile(
    r"\b(?:deliver\w*|shipping|ship|courier|discount\w*|offers?|sale|returns?|refund\w*|exchange|warranty|guarantee\w*|repair\w*|"
    r"resiz\w*|clean\w*|polish\w*|opening|hours|location|address|where are you|payments?|pay|installments?|cash|credit|loan|"
    r"buy back|sell my|weather|joke|news|recipe)\b|توصيل|شحن|خصم|عروض|ضمان|استرجاع|حفر|تصليح|اصلاح|موقع|عنوان|دفع|تقسيط|ساعات العمل")
# Services we cannot do even for a piece the customer owns ("repair my old chain").
_SERVICE = re.compile(r"\b(?:repair|resiz|clean|polish|buy back|sell my|refund|warranty)|تصليح|اصلاح|ضمان")
# Anything about the piece itself means the message is a request or an answer, whatever else it mentions.
_JEWELLERY = re.compile(
    r"\b(?:rings?|necklaces?|chains?|pendants?|bracelets?|bangles?|earrings?|gold|karats?|carats?|diamonds?|rubys?|rubies|sapphires?|"
    r"emeralds?|pearls?|stones?|size|budget|aed|quote|price|rose|white|yellow|stock|custom|photo|similar|piece|design)\b|\d\s*k\b"
    r"|خاتم|عقد|سلسلة|دلاية|سوار|اسورة|أقراط|ذهب|عيار|ألماس|ماس|ياقوت|زمرد|لؤلؤ|حجر|مقاس|ميزانية|سعر|عرض سعر|مخزون|مشابه")
# Small talk that needs no "sorry".
_SMALLTALK = re.compile(r"^(?:hi+|hello+|hey+|thanks?|thank you|ok+|okay|great|cool|nice|good|salam|مرحبا|شكرا|اهلا|تمام|حسنا)\W*$")


# Questions about the price or the time that have no piece in them ("what will it cost?", "how long will it take?"): the honest
# answer is the same every time (the jeweller prices and confirms), so it is fixed text.
_INFO = re.compile(r"\b(?:how much|what(?:'s| is| will)(?: it| that| this)?(?: cost| be| the price| the total)|how long|when (?:will|can|do)|"
                   r"how soon|what(?:'s| is) the (?:price|cost|total|timeline|time)|will it cost|does it cost)\b|كم (?:السعر|ثمن|تكلف)|متى")


def classify(text: str) -> str | None:
    t = rules.prepare(text or "").strip()
    if not t:
        return None
    if _HUMAN.search(t):
        return "human"
    if _INFO.search(t) and not _JEWELLERY.search(t):
        return "info"
    if _SERVICE.search(t) or (_UNSUPPORTED.search(t) and not _JEWELLERY.search(t)):
        return "unsupported"
    return None


def is_smalltalk(text: str) -> bool:
    return bool(_SMALLTALK.match(rules.prepare(text or "").strip()))


# The choices shown with the message: (label, the text sent when tapped). The text is worded so the assistant reads it as the
# request it stands for (see planner/stock_choice.wants_stock_first and classify "human").
CHIPS = {
    "en": {"stock": ("See stock pieces", "Show me the stock options"), "human": ("Talk to the jeweller", "I want to talk to the jeweller")},
    "ar": {"stock": ("اعرض القطع المتوفرة", "اعرض القطع المتوفرة"), "human": ("التحدث مع الصائغ", "أريد التحدث مع الصائغ")},
}


def help_chips(lang: str, *, stock: bool) -> list[dict]:
    c = CHIPS.get(lang, CHIPS["en"])
    out = [{"field": "help", "label": c["stock"][0], "value": c["stock"][1]}] if stock else []
    out.append({"field": "help", "label": c["human"][0], "value": c["human"][1]})
    return out
