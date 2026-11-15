"""Message templates (English and Arabic). The only place customer-facing text is assembled.

Rule: template *text* contains no digits at all. Every number is injected by code from the pricing
engine output (or from a fixed constant list such as the karat options), formatted by
``format_amount`` / ``format_number``. The LLM may choose a template and fill non-numeric slots; it
never writes a number. A test enforces the no-digits rule on every template.
"""
from __future__ import annotations

import re
from decimal import Decimal

from app.numcheck.format import format_amount, format_number
from app.pricing.types import Quote, QuoteKind
from app.spec.schema import KARATS

PIECES = {
    "en": {"ring": "ring", "necklace": "necklace", "bracelet": "bracelet", "earrings": "earrings",
           "pendant": "pendant", "bangle": "bangle", "other": "piece"},
    "ar": {"ring": "خاتم", "necklace": "عقد", "bracelet": "سوار", "earrings": "أقراط",
           "pendant": "دلاية", "bangle": "إسورة", "other": "قطعة"},
}
COLOURS = {"en": {"yellow": "yellow", "white": "white", "rose": "rose"},
           "ar": {"yellow": "أصفر", "white": "أبيض", "rose": "وردي"}}

TEMPLATES: dict[str, dict[str, str]] = {
    "en": {
        "greeting": "Hello! Tell us about the piece you would like. You can send a photo, a description, or both.",
        "ask_piece_type": "What type of piece is it: ring, necklace, bracelet, earrings, pendant or bangle?",
        "ask_karat": "Which gold karat would you like: {karat_options}?",
        "ask_colour": "Which gold colour would you like: yellow, white or rose?",
        "ask_size_ring": "What is your ring size?",
        "ask_size_length": "What length would you like, in centimetres?",
        "ask_stone_carat": "What carat weight would you like for the {stone}?",
        "ask_budget": "Do you have a budget in mind?",
        "received": "Thank you. We have your request and are preparing your quote.",
        "awaiting_approval": "Your quote is being checked by our jeweller. We will send it to you shortly.",
        "quote_exact": ("Your quote {ref}: {karat}K gold {piece}, total AED {total} including {vat_pct}% VAT, "
                        "at today's gold rate of AED {rate} per gram for {karat}K gold. Weight: {weight} g."),
        "quote_range": ("Your quote {ref}: {karat}K gold {piece}. Estimated price AED {total_low} to AED "
                        "{total_high} including {vat_pct}% VAT, at today's gold rate of AED {rate} per gram for "
                        "{karat}K gold. The estimate assumes a weight of {weight_low} to {weight_high} g. "
                        "Our jeweller will confirm the final weight and price."),
        "reprice_exact": ("Update to your quote {ref}: the gold rate has changed. Your new total is AED {total} "
                          "including {vat_pct}% VAT, at AED {rate} per gram for {karat}K gold. "
                          "The previous total was AED {old_total}."),
        "reprice_range": ("Update to your quote {ref}: the gold rate has changed. Your new estimate is AED "
                          "{total_low} to AED {total_high} including {vat_pct}% VAT, at AED {rate} per gram for "
                          "{karat}K gold. The previous estimate was AED {old_low} to AED {old_high}."),
        "follow_up": "Hello, just checking whether you have any questions about your quote {ref}. We are happy to help.",
        "preview_note": "The image is an illustration only, not the final piece.",
        "photo_read": "Thank you for the photo. The metal looks {colour} gold to us. Please tell us if that is not right.",
    },
    "ar": {
        "greeting": "أهلاً بك! أخبرنا عن القطعة التي تريدها. يمكنك إرسال صورة أو وصف أو كليهما.",
        "ask_piece_type": "ما نوع القطعة: خاتم أو عقد أو سوار أو أقراط أو دلاية أو إسورة؟",
        "ask_karat": "ما عيار الذهب الذي تريده: {karat_options}؟",
        "ask_colour": "ما لون الذهب الذي تريده: أصفر أو أبيض أو وردي؟",
        "ask_size_ring": "ما مقاس الخاتم؟",
        "ask_size_length": "ما الطول الذي تريده بالسنتيمتر؟",
        "ask_stone_carat": "كم قيراطاً تريد لحجر {stone}؟",
        "ask_budget": "هل لديك ميزانية محددة؟",
        "received": "شكراً لك. استلمنا طلبك ونقوم بإعداد عرض السعر.",
        "awaiting_approval": "عرض السعر قيد المراجعة من الصائغ. سنرسله إليك قريباً.",
        "quote_exact": ("عرض السعر {ref}: {piece} من الذهب عيار {karat}، بسعر إجمالي {total} درهم شاملاً ضريبة "
                        "القيمة المضافة {vat_pct}٪، بسعر الذهب اليوم {rate} درهم للجرام لعيار {karat}. "
                        "الوزن: {weight} جرام."),
        "quote_range": ("عرض السعر {ref}: {piece} من الذهب عيار {karat}. السعر التقديري من {total_low} إلى "
                        "{total_high} درهم شاملاً ضريبة القيمة المضافة {vat_pct}٪، بسعر الذهب اليوم {rate} درهم "
                        "للجرام لعيار {karat}. التقدير مبني على وزن من {weight_low} إلى {weight_high} جرام، "
                        "وسيؤكد الصائغ الوزن والسعر النهائي."),
        "reprice_exact": ("تحديث لعرض السعر {ref}: تغيّر سعر الذهب. السعر الإجمالي الجديد {total} درهم شاملاً "
                          "ضريبة القيمة المضافة {vat_pct}٪، بسعر {rate} درهم للجرام لعيار {karat}. "
                          "كان السعر السابق {old_total} درهم."),
        "reprice_range": ("تحديث لعرض السعر {ref}: تغيّر سعر الذهب. التقدير الجديد من {total_low} إلى "
                          "{total_high} درهم شاملاً ضريبة القيمة المضافة {vat_pct}٪، بسعر {rate} درهم للجرام "
                          "لعيار {karat}. كان التقدير السابق من {old_low} إلى {old_high} درهم."),
        "follow_up": "مرحباً، نود الاطمئنان إن كانت لديك أي أسئلة حول عرض السعر {ref}. يسعدنا مساعدتك.",
        "preview_note": "الصورة للتوضيح فقط وليست القطعة النهائية.",
        "photo_read": "شكراً على الصورة. يبدو لنا أن لون الذهب {colour}. يرجى إخبارنا إن لم يكن ذلك صحيحاً.",
    },
}

_DIGIT = re.compile(r"[0-9٠-٩۰-۹]")


def template_has_digits(text: str) -> bool:
    """True if the literal template text contains a digit (placeholders like {total} are fine)."""
    return bool(_DIGIT.search(text))


def karat_options(lang: str) -> str:
    items = [f"{format_number(k, lang)}K" if lang == "en" else format_number(k, lang) for k in KARATS]
    sep_last = " or " if lang == "en" else " أو "
    return ", ".join(items[:-1]) + sep_last + items[-1] if lang == "en" else "، ".join(items[:-1]) + sep_last + items[-1]


def render(name: str, lang: str, **vars) -> str:
    """Fill a template. Numbers must arrive as Decimal/int (never float) and are formatted here."""
    lang = lang if lang in TEMPLATES else "en"
    out = {}
    for k, v in vars.items():
        if isinstance(v, float):
            raise TypeError(f"{k}: floats are not allowed in messages; pass Decimal")
        if isinstance(v, Decimal):
            out[k] = format_amount(v, lang) if k.startswith(("total", "old", "rate")) else format_number(v, lang)
        elif isinstance(v, int) and not isinstance(v, bool):
            out[k] = format_number(v, lang)
        else:
            out[k] = v
    return TEMPLATES[lang][name].format(**out)


def quote_message(quote: Quote, lang: str, *, ref: str, piece_type: str | None, previous: Quote | None = None) -> str:
    lang = lang if lang in TEMPLATES else "en"
    piece = PIECES[lang].get(piece_type or "other", PIECES[lang]["other"])
    common = dict(ref=ref, piece=piece, karat=quote.karat, vat_pct=quote.vat_rate * 100, rate=quote.gold_rate_aed_per_g)
    if quote.kind is QuoteKind.EXACT:
        if previous is None:
            return render("quote_exact", lang, total=quote.total_low, weight=quote.weight_low_g, **common)
        return render("reprice_exact", lang, total=quote.total_low, old_total=previous.total_low, **common)
    rng = dict(total_low=quote.total_low, total_high=quote.total_high, **common)
    if previous is None:
        return render("quote_range", lang, weight_low=quote.weight_low_g, weight_high=quote.weight_high_g, **rng)
    return render("reprice_range", lang, old_low=previous.total_low, old_high=previous.total_high, **rng)
