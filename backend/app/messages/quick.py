"""Tap-to-answer suggestions shown under the agent's latest question. All options are constants or code-computed figures."""
from __future__ import annotations

from decimal import Decimal

from app.numcheck.format import format_number
from app.pricing.suggest import CARAT_OPTIONS_SHORT
from app.spec.schema import KARATS

COLOUR = {"en": {"yellow": "Yellow gold", "white": "White gold", "rose": "Rose gold"},
          "ar": {"yellow": "ذهب أصفر", "white": "ذهب أبيض", "rose": "ذهب وردي"}}
PIECE = {"en": {"ring": "Ring", "necklace": "Necklace", "bracelet": "Bracelet", "earrings": "Earrings",
                "pendant": "Pendant", "bangle": "Bangle"},
         "ar": {"ring": "خاتم", "necklace": "عقد", "bracelet": "سوار", "earrings": "أقراط", "pendant": "دلاية",
                "bangle": "إسورة"}}
STONE = {"en": {"diamond": "Diamond", "ruby": "Ruby", "sapphire": "Sapphire", "emerald": "Emerald", "pearl": "Pearl"},
         "ar": {"diamond": "ألماس", "ruby": "ياقوت", "sapphire": "سفير", "emerald": "زمرد", "pearl": "لؤلؤ"}}
YES = {"en": "Yes, that size", "ar": "نعم، هذا الحجم"}


YESNO = {"en": ("Yes", "No"), "ar": ("نعم", "لا")}
SIDE_CARAT_OPTIONS = tuple(Decimal(x) for x in ("0.01", "0.02", "0.03", "0.05"))  # small side stones, per stone


def quick_replies(pending: list[str], suggestion: dict | None, lang: str, confirming: list[str] | None = None,
                  size_options: list | None = None) -> list[dict]:
    lang = lang if lang in ("en", "ar") else "en"
    out: list[dict] = []
    for field in pending:
        if field in (confirming or []):
            yes, no = YESNO[lang]
            out += [{"field": field, "label": yes, "value": "yes" if lang == "en" else "نعم"},
                    {"field": field, "label": no, "value": "no" if lang == "en" else "لا"}]
        elif field == "size" and size_options:  # undecided between two sizes: one tap for each
            out += [{"field": field, "label": format_number(Decimal(str(c)), lang), "value": str(c)} for c in size_options]
        elif field == "karat":
            out += [{"field": field, "label": f"{format_number(k, lang)}K" if lang == "en" else f"{format_number(k, lang)}",
                     "value": f"{k}K" if lang == "en" else f"عيار {k}"} for k in KARATS]
        elif field == "colour":
            out += [{"field": field, "label": label, "value": label} for label in COLOUR[lang].values()]
        elif field == "piece_type":
            out += [{"field": field, "label": label, "value": label} for label in PIECE[lang].values()]
        elif field in ("stone_type", "side_stone_type"):
            out += [{"field": field, "label": label, "value": label} for label in STONE[lang].values()]
        elif field == "side_stone_carat":
            out += [{"field": field, "label": f"{format_number(c, lang)} ct" if lang == "en" else f"{format_number(c, lang)} قيراط",
                     "value": f"{c} carat" if lang == "en" else f"{c} قيراط"} for c in SIDE_CARAT_OPTIONS]
        elif field == "stone_carat":
            if suggestion:
                out.append({"field": field, "label": YES[lang], "value": "yes" if lang == "en" else "نعم"})
            out += [{"field": field, "label": f"{format_number(c, lang)} ct" if lang == "en" else f"{format_number(c, lang)} قيراط",
                     "value": f"{c} carat" if lang == "en" else f"{c} قيراط"} for c in CARAT_OPTIONS_SHORT]
    return out[:14]
