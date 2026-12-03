"""Tap-to-answer suggestions shown under the agent's latest question. All options are constants or code-computed figures."""
from __future__ import annotations

from decimal import Decimal

from app.numcheck.format import format_amount, format_number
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
ASK_SIZE_JEWELLER = {
    "en": ("Ask jeweller to recommend", "Please ask the jeweller to recommend a size within my budget"),
    "ar": ("استشارة الصائغ", "أرجو أن يقترح الصائغ حجماً يناسب ميزانيتي"),
}


YESNO = {"en": ("Yes", "No"), "ar": ("نعم", "لا")}
JUST_ONE = {"en": ("Just one, {k}", "Just one piece, in {k}K"), "ar": ("قطعة واحدة، عيار {k}", "قطعة واحدة فقط، عيار {k}")}
TWO_PIECES = {"en": "Two separate pieces", "ar": "قطعتين منفصلتين"}
SIDE_CARAT_OPTIONS = tuple(Decimal(x) for x in ("0.01", "0.02", "0.03", "0.05"))  # small side stones, per stone


STOCK_CHOICE = {  # the three answers to "stock options, a custom quote, or both?": (label, text sent as the answer)
    "en": [("Stock options", "Show me the stock options"), ("Custom quote", "A custom quote"), ("Both", "Both")],
    "ar": [("خيارات المخزون", "أرني خيارات المخزون"), ("عرض مخصص", "عرض سعر مخصص"), ("الاثنين", "الاثنين معاً")],
}
PICK_CONFIRM = {
    "en": [("Yes, send it", "Yes, please send it"), ("Choose another", "I'd like to choose another piece"), ("Change something", "I want to change something")],
    "ar": [("نعم، أرسلها", "نعم، أرسلها من فضلك"), ("اختيار قطعة أخرى", "أريد اختيار قطعة أخرى"), ("تغيير شيء", "أريد تغيير شيء")],
}
NONE_OF_THESE = {"en": ("None of these", "None of these, a custom quote"), "ar": ("لا شيء منها", "لا شيء منها، عرض مخصص")}
MORE_STOCK = {"en": ("Show more options", "Show me more options"), "ar": ("عرض خيارات أخرى", "أرني خيارات أخرى")}
MORE_STOCK_CONFIRM = {
    "en": [("Show more matching options", "Yes, show me more matching options"),
           ("Keep these", "No, I'll choose from these")],
    "ar": [("عرض خيارات مطابقة أكثر", "نعم، أرني خيارات مطابقة أكثر"),
           ("الاختيار من هذه", "لا، سأختار من هذه")],
}


CONFIRM = {  # the answers to "is that right, and is the budget fixed?": (label, text sent)
    "en": [("Yes, that's right", "Yes, that's right"), ("Budget is flexible", "Yes, and my budget is flexible"),
           ("Budget is fixed", "Yes, but my budget is fixed"), ("Change something", "I want to change something")],
    "ar": [("نعم، صحيح", "نعم، صحيح"), ("الميزانية مرنة", "نعم، وميزانيتي مرنة"),
           ("الميزانية ثابتة", "نعم، لكن ميزانيتي ثابتة"), ("تغيير شيء", "أريد تغيير شيء")],
}
QUANTITY_CONFIRM = {"en": [("Yes, that's right", "Yes, that's right"),
                           ("No, I mean something else", "No, I mean something else")],
                    "ar": [("نعم، هذا صحيح", "نعم، هذا صحيح"),
                           ("لا، أقصد شيئاً آخر", "لا، أقصد شيئاً آخر")]}
MULTI_ORDER_CONFIRM = {"en": [("Yes, that's right", "Yes, that's right"),
                              ("No, correct the sizes", "No, correct the sizes")],
                       "ar": [("نعم، هذا صحيح", "نعم، هذا صحيح"),
                              ("لا، أريد تصحيح المقاسات", "لا، أريد تصحيح المقاسات")]}
BUDGET = {
    "en": [("Under AED 3,000", "My budget is under AED 3000"), ("AED 3,000 to 6,000", "My budget is up to AED 6000"),
           ("AED 6,000 to 10,000", "My budget is up to AED 10000"), ("No fixed budget", "I do not have a fixed budget")],
    "ar": [("أقل من ٣٬٠٠٠ درهم", "ميزانيتي أقل من 3000 درهم"), ("٣٬٠٠٠ إلى ٦٬٠٠٠ درهم", "ميزانيتي حتى 6000 درهم"),
           ("٦٬٠٠٠ إلى ١٠٬٠٠٠ درهم", "ميزانيتي حتى 10000 درهم"), ("لا توجد ميزانية ثابتة", "ليس لدي ميزانية ثابتة")],
}
SIZE_FINDER = "__size_help__"  # the chat opens its size finder instead of sending this text
SIZE_HELP = {
    "en": [("Help me find my size", SIZE_FINDER), ("I'll decide later", "I don't know my size, I will decide later")],
    "ar": [("ساعدني في معرفة مقاسي", SIZE_FINDER), ("سأحدده لاحقاً", "لا أعرف مقاسي، سأحدده لاحقاً")],
}


def quick_replies(pending: list[str], suggestion: dict | None, lang: str, confirming: list[str] | None = None,
                  size_options: list | None = None, stock_options: list[dict] | None = None,
                  karat_candidates: list | None = None, carat_candidates: list | None = None, has_budget: bool = True,
                  pick_disambiguation_number: int | None = None, pick_to_confirm: str | None = None,
                  budget_candidates: list | None = None, has_more_options: bool = False,
                  has_reference_photo: bool = False) -> list[dict]:
    lang = lang if lang in ("en", "ar") else "en"
    out: list[dict] = []
    offered = {"karat": karat_candidates, "size": size_options, "stone_carat": carat_candidates}
    confirming = [f for f in confirming or [] if not offered.get(f)]  # a question between two values is not a yes / no one
    for field in pending:
        if field in (confirming or []) and field in ("stone_type", "side_stone_type"):
            out += [{"field": field, "label": label, "value": label} for label in STONE[lang].values()]  # "a diamond, or another stone?"
        elif field in (confirming or []):
            yes, no = YESNO[lang]
            out += [{"field": field, "label": yes, "value": "yes" if lang == "en" else "نعم"},
                    {"field": field, "label": no, "value": "no" if lang == "en" else "لا"}]
        elif field == "stock_choice":  # a three-way choice, not free text
            out += [{"field": field, "label": label, "value": value} for label, value in STOCK_CHOICE[lang]]
        elif field == "confirm":  # the read-back before the quote
            out += [{"field": field, "label": label, "value": value} for i, (label, value) in enumerate(CONFIRM[lang])
                    if has_budget or i in (0, 3)]  # no budget was given: nothing to call fixed or flexible
        elif field == "quantity_confirm":
            out += [{"field": field, "label": label, "value": value} for label, value in QUANTITY_CONFIRM[lang]]
        elif field == "multi_order_confirm":
            out += [{"field": field, "label": label, "value": value} for label, value in MULTI_ORDER_CONFIRM[lang]]
        elif field == "pick_confirm":  # the chosen piece read back: send it, pick again, or change something
            out += [{"field": field, "label": label, "value": value} for label, value in PICK_CONFIRM[lang]]
        elif field == "stock_pick":
            name = "name_ar" if lang == "ar" else "name_en"
            out += [{"field": field, "label": o.get(name) or o["sku"], "value": o.get(name) or o["sku"]} for o in stock_options or []]
            if has_more_options:
                out.append({"field": field, "label": MORE_STOCK[lang][0], "value": MORE_STOCK[lang][1]})
            out.append({"field": field, "label": NONE_OF_THESE[lang][0], "value": NONE_OF_THESE[lang][1]})
        elif field == "stock_more_confirmation":
            out += [{"field": field, "label": label, "value": value} for label, value in MORE_STOCK_CONFIRM[lang]]
        elif field == "pick_disambiguation" and pick_disambiguation_number:
            number = format_number(Decimal(pick_disambiguation_number), lang)
            name_key = "name_ar" if lang == "ar" else "name_en"
            target = next((o for i, o in enumerate(stock_options or [], 1) if i == pick_disambiguation_number), None)
            if target:
                target_name = target.get(name_key) or target["sku"]
                label = target_name if pick_to_confirm else f"{number}: {target_name}"
                out.append({"field": field, "label": label, "value": target_name})
            quantity_label = f"الكمية: {number}" if lang == "ar" else f"Quantity {number}"
            quantity_value = f"{number} قطع" if lang == "ar" else f"{number} pieces"
            out.append({"field": field, "label": quantity_label, "value": quantity_value})
        elif field == "size" and not size_options:  # not sure of a ring/bangle size: a guided finder, or leave it for the shop
            helpers = SIZE_HELP[lang]
            out += [{"field": field, "label": helpers[0][0], "value": helpers[0][1]}, {"field": field, "label": helpers[1][0], "value": helpers[1][1]}]
        elif field == "size" and size_options:  # undecided between two sizes: one tap for each
            out += [{"field": field, "label": format_number(Decimal(str(c)), lang), "value": str(c)} for c in size_options]
        elif field == "karat" and len(karat_candidates or []) == 2:  # "22K or 24K: one piece, or two?": each answer is a tap
            for k in karat_candidates:
                label, value = JUST_ONE[lang]
                shown = f"{format_number(k, lang)}K" if lang == "en" else format_number(k, lang)
                out.append({"field": field, "label": label.format(k=shown), "value": value.format(k=k)})
            out.append({"field": field, "label": TWO_PIECES[lang], "value": TWO_PIECES[lang]})
        elif field == "karat":  # undecided between karats: one tap for each of those, not the whole list
            out += [{"field": field, "label": f"{format_number(k, lang)}K" if lang == "en" else f"{format_number(k, lang)}",
                     "value": f"{k}K" if lang == "en" else f"عيار {k}"} for k in (karat_candidates or KARATS)]
        elif field == "budget_aed":  # a budget is a range for most people: tap one, or type their own
            out += [{"field": field, "label": label, "value": value} for label, value in BUDGET[lang]]
        elif field == "budget_range" and budget_candidates:
            for candidate in budget_candidates:
                amount = format_amount(Decimal(str(candidate)), lang, places=0)
                if lang == "ar":
                    out.append({"field": field, "label": f"{amount} درهم كحد أقصى", "value": f"{amount} درهم"})
                else:
                    out.append({"field": field, "label": f"AED {amount} maximum", "value": f"AED {amount}"})
        elif field == "colour":
            out += [{"field": field, "label": label, "value": label} for label in COLOUR[lang].values()]
        elif field == "piece_type":
            out += [{"field": field, "label": label, "value": label} for label in PIECE[lang].values()]
        elif field in ("stone_type", "side_stone_type"):
            out += [{"field": field, "label": label, "value": label} for label in STONE[lang].values()]
        elif field == "side_stone_carat":
            out += [{"field": field, "label": f"{format_number(c, lang)} ct" if lang == "en" else f"{format_number(c, lang)} قيراط",
                     "value": f"{c} carat" if lang == "en" else f"{c} قيراط"} for c in SIDE_CARAT_OPTIONS]
        elif field == "stone_carat" and carat_candidates:  # undecided between two sizes: one tap for each
            out += [{"field": field, "label": f"{format_number(Decimal(str(c)), lang)} ct" if lang == "en" else f"{format_number(Decimal(str(c)), lang)} قيراط",
                     "value": f"{c} carat" if lang == "en" else f"{c} قيراط"} for c in carat_candidates]
        elif field == "stone_carat":
            if suggestion:
                out.append({"field": field, "label": YES[lang], "value": "yes" if lang == "en" else "نعم"})
                label, value = ASK_SIZE_JEWELLER[lang]
                out.append({"field": field, "label": label, "value": value})
            else:
                out += [{"field": field, "label": f"{format_number(c, lang)} ct" if lang == "en" else f"{format_number(c, lang)} قيراط",
                         "value": f"{c} carat" if lang == "en" else f"{c} قيراط"} for c in CARAT_OPTIONS_SHORT]
                if has_reference_photo:
                    out.append({"field": field, "label": "Not sure, like my photo" if lang == "en" else "لست متأكداً، مثل صورتي",
                                "value": "I don't know the size, I want it just like the photo" if lang == "en" else "لا أعرف الحجم، أريده مثل الصورة"})
    return out[:14]
