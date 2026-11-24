"""Message templates (English and Arabic). The only place customer-facing text is assembled.

Rule: template *text* contains no digits at all. Every number is injected by code from the pricing
engine output (or from a fixed constant list such as the karat options), formatted by
``format_amount`` / ``format_number``. The LLM may choose a template and fill non-numeric slots; it
never writes a number. A test enforces the no-digits rule on every template.
"""
from __future__ import annotations

import re
from decimal import Decimal

from app.numcheck.format import format_amount, format_number  # noqa: F401  (format_amount re-exported)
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
        "help_unsupported": "I can't help with that here, but the jeweller can. I can price custom jewellery and show you stock pieces.",
        "help_unclear": "Sorry, I didn't catch that.",
        "help_question": ("Good question. I can't answer everything in this chat, but I can show you the pieces we have in stock, "
                          "or the jeweller can talk it through with you. Or just tell me what you would like and I'll carry on."),
        "help_info": ("The jeweller prices your piece once you have confirmed the details, and checks every quote before it reaches you. "
                      "The price and the timeline will appear here with your quote."),
        "help_choice_explain": ("A stock piece is ready-made and priced exactly. A custom piece is made to your exact spec, and its price is an "
                                "estimate that the jeweller confirms. Which would you like: stock options, a custom quote, or both?"),
        "help_more_options": ("Those are the closest pieces we have in stock. If none of them is right, tap None of these and I will "
                              "prepare a custom piece for you, or tap Talk to the jeweller."),
        "stock_none_after_change": ("We don't have a similar piece in {change} in stock, so I'll prepare it as a custom piece. "
                                    "I'll ask just a few more questions."),
        "pick_confirm": ("You've chosen the {piece}: {karat}K {colour} gold, AED {price} (exact price, VAT included). "
                         "Shall I send this to the jeweller for approval?"),
        "pick_change_what": ("Of course. Tell me what you would like to change, for example the karat or the stone size, and I'll prepare "
                             "a custom piece based on this one."),
        "help_pick_again": ("These are the closest pieces we have in stock. Tap one to choose it, tell me which one you mean, or choose "
                            "None of these and I will prepare a custom quote."),
        "advice_karat": ("No problem. {karat_a}K is the classic choice for gold jewellery, and {karat_b}K is the usual choice for a piece set "
                         "with stones because it is harder-wearing. Which would you like? You can also tap Talk to the jeweller."),
        "advice_colour": ("No problem. Yellow gold is the traditional choice, rose gold looks warm and modern, and white gold suits "
                          "diamonds. Which would you like?"),
        "handover_wait": "Noted. The jeweller already has your request and will contact you shortly.",
        "help_handover": "I could not get everything I need to price this, so I've asked the jeweller to contact you.",
        "help_human": "Of course. I've asked the jeweller to contact you.",
        "help_stuck": "I'm having trouble understanding. I've asked the jeweller to contact you.",
        "ask_karat": "Which gold karat would you like: {karat_options}?",
        "ask_karat_clarify": "You mentioned {karat_options}. Which one should we quote?",
        "photo_seen_both": ("Thanks for the photo. I can see {metal} metal and about {count} small stones. I will use it as your reference "
                            "and the jeweller will check the details."),
        "photo_seen_metal": "Thanks for the photo. I can see {metal} metal. I will use it as your reference and the jeweller will check the details.",
        "photo_seen_stones": ("Thanks for the photo. I can see about {count} small stones. I will use it as your reference and the jeweller "
                              "will check the details."),
        "readback": ("Before I prepare your quote, let me check I have this right: {summary}. Is that all correct, "
                            "or would you like to change something?"),
        "readback_budget": ("Before I prepare your quote, let me check I have this right: {summary}, with a budget of AED {budget}. "
                                   "Is that all correct, and is the budget fixed or is there some room?"),
        "readback_b": "Let me make sure I have this right before I prepare your quote: {summary}. Is everything correct, or would you like to change something?",
        "readback_c": "Here is what I have so far: {summary}. Is that all correct, or would you like to change something?",
        "readback_budget_b": ("Let me make sure I have this right before I prepare your quote: {summary}, with a budget of AED {budget}. "
                              "Is everything correct, and is the budget fixed or is there some room?"),
        "readback_budget_c": "Here is what I have so far: {summary}, with a budget of AED {budget}. Is that all correct, and is the budget fixed or flexible?",
        "readback_change": "Of course. What would you like to change?",
        "ask_stone_carat_clarify": "We can make the {stone} in either size. You mentioned {carat_options} carat: which one would you like?",
        "ask_colour": "Which gold colour would you like: yellow, white or rose?",
        "ask_size_ring": "What is your ring size? If you are not sure, tap \"Help me find my size\".",
        "ask_size_bangle": "What is your bangle size, in inches? If you are not sure, tap \"Help me find my size\".",
        "ask_size_length": "What length would you like, in centimetres?",
        "ask_size_clarify": "You mentioned more than one size ({size_options}). Which one should we make it?",
        "ask_stone_type": "Which stone is the centre stone: diamond, ruby, sapphire, emerald or something else?",
        "ask_stone_carat": "What size would you like for the {stone}, in carat? Common sizes are {carat_options}.",
        "ask_stone_carat_fit": ("To keep your piece around AED {budget}, a {stone} of about {suggested_carat} carat would fit, "
                                "at an estimated AED {suggested_low} to AED {suggested_high}. Would you like that size, or a different one?"),
        "ask_budget": "Do you have a budget in mind?",
        "ask_stock_choice": ("We have some similar pieces in stock, or we can make this to your exact spec. "
                             "Would you like to see the stock options, a custom quote, or both?"),
        "stock_note_karat": ("Please note: none of these pieces is {karat_value}K. The closest we have are {stock_karats} gold. "
                             "We can make a custom piece in {karat_value}K."),
        "stock_note_colour": ("Please note: none of these pieces is {colour} gold. The closest we have are {stock_colours} gold. "
                              "We can make a custom piece in {colour} gold."),
        "stock_note_carat": ("Please note: none of these pieces has a {carat_value} carat {stone}. The closest we have are about {stock_carats} "
                             "carat. We can make a custom piece with a {carat_value} carat {stone}."),
        "stock_note_both": ("Please note: none of these pieces is {karat_value}K {colour} gold, as you asked. The closest we have are "
                            "{stock_karats} {stock_colours} gold. We can make a custom piece exactly to your spec."),
        "order_confirmed": ("Thank you, your order is confirmed. Your reference is {ref}. Our workshop will start on your piece "
                            "and we will keep you updated here."),
        "order_ready": "Good news: your piece is ready. Your reference is {ref}. We will be in touch about collection or delivery.",
        "order_delivered": "Your piece has been handed over. Thank you for choosing us. Your reference was {ref}.",
        "stock_options_intro": "Here are the closest pieces we have in stock, each at its exact price. Which one would you like?",
        "bundle_intro": ("Our jeweller approved both options for you: a piece made to your exact spec, and a piece from our stock. "
                         "Please accept the one you prefer."),
        "bundle_intro_karats": ("Our jeweller approved both options for you: the same piece in two different karats. "
                                "Please accept the one you prefer."),
        "ask_side_stone_type": "What kind of stones would you like for the {count} stones: diamonds, or another stone?",
        "ask_side_stone_carat": "What size should each of the {count} {stone} be, in carat? Small stones are often a few hundredths of a carat.",
        "ask_side_stone_carat_one": "What size should the {stone} be, in carat? A small stone is often a few hundredths of a carat.",
        "confirm_side_stone_type": "Just to be sure, are the {count} stones {stone_name}, or a different stone?",
        "confirm_side_stone_carat": "Just to be sure, is each of the {count} stones about {carat_value} carat?",
        "ask_side_stone_type_generic": "Are the side stones diamonds, or a different stone?",
        "ask_side_stone_carat_generic": "What size should each of the side stones be, in carat? Small stones are often a few hundredths of a carat.",
        "confirm_side_stone_type_generic": "Just to be sure, are the side stones {stone_name}, or a different stone?",
        "confirm_side_stone_carat_generic": "Just to be sure, is each of the side stones about {carat_value} carat?",
        "confirm_karat": "Just to be sure, is it {karat_value}K gold?",
        "confirm_size": "Just to be sure, is your size {size_value}?",
        "confirm_stone_carat": "Just to be sure, is the {stone} about {carat_value} carat?",
        "confirm_stone_type": "Just to be sure, is the centre stone a {stone_name}, or a different stone?",
        "confirm_colour": "Just to be sure, is it {colour} gold?",
        "confirm_piece_type": "Just to be sure, is it a {piece}?",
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
        "help_unsupported": "لا أستطيع المساعدة في ذلك هنا، لكن الصائغ يستطيع. يمكنني تسعير المجوهرات المصممة حسب الطلب وعرض القطع المتوفرة.",
        "help_unclear": "عذراً، لم أفهم ذلك.",
        "help_question": "سؤال جيد. لا أستطيع الإجابة عن كل شيء هنا، لكن يمكنني أن أعرض لك القطع المتوفرة في المخزون، أو يمكن للصائغ أن يتحدث معك. أو أخبرني بما تريده وأكمل معك.",
        "help_info": "يسعّر الصائغ قطعتك بعد أن تؤكد التفاصيل، ويراجع كل عرض قبل أن يصلك. سيظهر السعر والمدة هنا مع عرضك.",
        "help_choice_explain": ("القطعة الجاهزة مصنوعة مسبقاً وسعرها نهائي. القطعة المخصصة تُصنع حسب مواصفاتك وسعرها تقديري يؤكده الصائغ. "
                                "ماذا تفضل: خيارات المخزون أم عرض مخصص أم الاثنين؟"),
        "help_more_options": "هذه أقرب القطع المتوفرة لدينا. إن لم تناسبك أي منها فاختر لا شيء منها وسأجهّز لك قطعة مخصصة، أو تحدث مع الصائغ.",
        "stock_none_after_change": "لا توجد لدينا قطعة مشابهة بـ{change} في المخزون، لذا سأجهّز لك قطعة مخصصة وأسألك بضعة أسئلة فقط.",
        "pick_confirm": "اخترت {piece}: ذهب {colour} عيار {karat}، السعر {price} درهم (سعر نهائي شامل الضريبة). هل أرسلها إلى الصائغ للموافقة؟",
        "pick_change_what": "بالتأكيد. أخبرني بما تريد تغييره، مثل العيار أو حجم الحجر، وسأجهّز لك قطعة مخصصة مبنية على هذه القطعة.",
        "help_pick_again": "هذه أقرب القطع المتوفرة لدينا. اضغط على قطعة لاختيارها، أو أخبرني أيها تقصد، أو اختر لا شيء منها لأجهّز لك عرضاً مخصصاً.",
        "advice_karat": ("لا مشكلة. عيار {karat_a} هو الخيار الكلاسيكي للمجوهرات الذهبية، وعيار {karat_b} هو المعتاد للقطع المرصعة لأنه أكثر متانة. "
                         "أيهما تفضل؟ ويمكنك أيضاً الضغط على التحدث مع الصائغ."),
        "advice_colour": "لا مشكلة. الذهب الأصفر هو الخيار التقليدي، والوردي دافئ وعصري، والأبيض يناسب الألماس. أيها تفضل؟",
        "handover_wait": "تم التسجيل. الصائغ لديه طلبك وسيتواصل معك قريباً.",
        "help_handover": "لم أستطع الحصول على كل ما يلزم للتسعير، لذلك طلبت من الصائغ التواصل معك.",
        "help_human": "بالتأكيد. طلبت من الصائغ التواصل معك.",
        "help_stuck": "أواجه صعوبة في الفهم. طلبت من الصائغ التواصل معك.",
        "ask_karat": "ما عيار الذهب الذي تريده: {karat_options}؟",
        "ask_karat_clarify": "ذكرت {karat_options}. أيهما تريد أن نسعّر؟",
        "photo_seen_both": "شكراً على الصورة. أرى معدناً {metal} وحوالي {count} أحجار صغيرة. سأعتمدها مرجعاً وسيراجع الصائغ التفاصيل.",
        "photo_seen_metal": "شكراً على الصورة. أرى معدناً {metal}. سأعتمدها مرجعاً وسيراجع الصائغ التفاصيل.",
        "photo_seen_stones": "شكراً على الصورة. أرى حوالي {count} أحجار صغيرة. سأعتمدها مرجعاً وسيراجع الصائغ التفاصيل.",
        "readback": "قبل أن أجهّز عرض السعر، أتأكد أنني فهمت طلبك: {summary}. هل كل شيء صحيح، أم تريد تغيير شيء؟",
        "readback_budget": ("قبل أن أجهّز عرض السعر، أتأكد أنني فهمت طلبك: {summary}، وميزانيتك {budget} درهم. "
                                   "هل كل شيء صحيح، وهل الميزانية ثابتة أم يوجد مجال؟"),
        "readback_b": "للتأكد قبل أن أجهّز عرض السعر: {summary}. هل كل شيء صحيح، أم تريد تغيير شيء؟",
        "readback_c": "هذا ما لدي حتى الآن: {summary}. هل هو صحيح، أم تريد تغيير شيء؟",
        "readback_budget_b": "للتأكد قبل أن أجهّز عرض السعر: {summary}، وميزانيتك {budget} درهم. هل كل شيء صحيح، وهل الميزانية ثابتة أم يوجد مجال؟",
        "readback_budget_c": "هذا ما لدي حتى الآن: {summary}، وميزانيتك {budget} درهم. هل هو صحيح، وهل الميزانية ثابتة أم مرنة؟",
        "readback_change": "بالتأكيد. ماذا تريد أن تغيّر؟",
        "ask_stone_carat_clarify": "يمكننا صنع {stone} بأي من الحجمين. ذكرت {carat_options} قيراط: أيهما تريد؟",
        "ask_colour": "ما لون الذهب الذي تريده: أصفر أو أبيض أو وردي؟",
        "ask_size_ring": "ما مقاس الخاتم؟ إن لم تكن متأكداً فاضغط \"ساعدني في معرفة مقاسي\".",
        "ask_size_bangle": "ما مقاس الإسورة بالإنش؟ إن لم تكن متأكداً فاضغط \"ساعدني في معرفة مقاسي\".",
        "ask_size_length": "ما الطول الذي تريده بالسنتيمتر؟",
        "ask_size_clarify": "ذكرت أكثر من مقاس ({size_options}). أيهما تريد؟",
        "ask_stone_type": "ما نوع الحجر الرئيسي: ألماس أو ياقوت أو سفير أو زمرد أو غير ذلك؟",
        "ask_stone_carat": "ما الحجم الذي تريده بالقيراط بالنسبة إلى {stone}؟ الأحجام الشائعة هي {carat_options}.",
        "ask_stone_carat_fit": ("للبقاء ضمن ميزانيتك البالغة نحو {budget} درهم، يناسبك {stone} بحجم {suggested_carat} قيراط تقريباً، "
                                "بسعر تقديري من {suggested_low} إلى {suggested_high} درهم. هل يناسبك هذا الحجم أم تفضّل حجماً آخر؟"),
        "ask_budget": "هل لديك ميزانية محددة؟",
        "ask_stock_choice": ("لدينا بعض القطع المشابهة في المخزون، ويمكننا أيضاً تصنيع القطعة حسب مواصفاتك بالضبط. "
                             "هل تود الاطلاع على خيارات المخزون، أم عرض سعر مخصص، أم الاثنين معاً؟"),
        "stock_note_karat": ("ملاحظة: لا توجد بين هذه القطع قطعة بعيار {karat_value}. أقرب ما لدينا هو ذهب {stock_karats}. "
                             "يمكننا صنع قطعة مخصصة بعيار {karat_value}."),
        "stock_note_colour": ("ملاحظة: لا توجد بين هذه القطع قطعة بذهب {colour}. أقرب ما لدينا هو ذهب {stock_colours}. "
                              "يمكننا صنع قطعة مخصصة بذهب {colour}."),
        "stock_note_carat": ("ملاحظة: لا توجد بين هذه القطع قطعة بحجر {stone} بوزن {carat_value} قيراط. أقرب ما لدينا حوالي {stock_carats} قيراط. "
                             "يمكننا صنع قطعة مخصصة بحجر {stone} بوزن {carat_value} قيراط."),
        "stock_note_both": ("ملاحظة: لا توجد بين هذه القطع قطعة بعيار {karat_value} وبذهب {colour} كما طلبت. أقرب ما لدينا هو "
                            "{stock_karats} بذهب {stock_colours}. يمكننا صنع قطعة مخصصة تماماً حسب مواصفاتك."),
        "order_confirmed": "شكراً لك، تم تأكيد طلبك. رقمك المرجعي {ref}. سيبدأ الورشة العمل على قطعتك وسنوافيك بالمستجدات هنا.",
        "order_ready": "أخبار سارة: قطعتك جاهزة. رقمك المرجعي {ref}. سنتواصل معك بشأن الاستلام أو التوصيل.",
        "order_delivered": "تم تسليم قطعتك. شكراً لاختيارك لنا. كان رقمك المرجعي {ref}.",
        "stock_options_intro": "هذه أقرب القطع المتوفرة لدينا في المخزون، وكل قطعة بسعرها النهائي. أي قطعة تفضل؟",
        "bundle_intro": ("اعتمد الصائغ الخيارين لك: قطعة مصنوعة حسب مواصفاتك بالضبط، وقطعة من مخزوننا. "
                         "يرجى قبول الخيار الذي تفضله."),
        "bundle_intro_karats": ("اعتمد الصائغ الخيارين لك: القطعة نفسها بعيارين مختلفين. "
                                "يرجى قبول الخيار الذي تفضله."),
        "ask_side_stone_type": "ما نوع الأحجام الـ{count} التي تريدها: ألماس أم حجر آخر؟",
        "ask_side_stone_carat": "ما حجم كل واحد من الأحجار الـ{count} ({stone}) بالقيراط؟ الأحجام الصغيرة غالباً أجزاء من مئة من القيراط.",
        "ask_side_stone_carat_one": "ما حجم {stone} بالقيراط؟ الحجر الصغير غالباً بضعة أجزاء من مئة من القيراط.",
        "confirm_side_stone_type": "للتأكد فقط، هل الأحجار الـ{count} من نوع {stone_name} أم حجر آخر؟",
        "confirm_side_stone_carat": "للتأكد فقط، هل كل حجر من الأحجار الـ{count} نحو {carat_value} قيراط؟",
        "ask_side_stone_type_generic": "هل الأحجار الجانبية ألماس أم حجر آخر؟",
        "ask_side_stone_carat_generic": "ما حجم كل واحد من الأحجار الجانبية بالقيراط؟ الأحجام الصغيرة غالباً أجزاء من مئة من القيراط.",
        "confirm_side_stone_type_generic": "للتأكد فقط، هل الأحجار الجانبية من نوع {stone_name} أم حجر آخر؟",
        "confirm_side_stone_carat_generic": "للتأكد فقط، هل كل حجر من الأحجار الجانبية نحو {carat_value} قيراط؟",
        "confirm_karat": "للتأكد فقط، هل هو ذهب عيار {karat_value}؟",
        "confirm_size": "للتأكد فقط، هل مقاسك {size_value}؟",
        "confirm_stone_carat": "للتأكد فقط، هل حجم {stone} نحو {carat_value} قيراط؟",
        "confirm_stone_type": "للتأكد فقط، هل الحجر الرئيسي {stone_name} أم حجر آخر؟",
        "confirm_colour": "للتأكد فقط، هل هو ذهب {colour}؟",
        "confirm_piece_type": "للتأكد فقط، هل هي {piece}؟",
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


def format_vars(lang: str, **vars) -> dict[str, str]:
    """Format numbers for display. Numbers must arrive as Decimal/int (never float) so that only code-made values appear."""
    out = {}
    for k, v in vars.items():
        if isinstance(v, float):
            raise TypeError(f"{k}: floats are not allowed in messages; pass Decimal")
        if isinstance(v, Decimal):
            if k == "budget" and v == v.to_integral():
                out[k] = format_amount(v, lang, places=0)  # the customer's own round figure: "5,000"
            elif k.startswith(("total", "old", "rate", "budget", "suggested_low", "suggested_high")):
                out[k] = format_amount(v, lang)
            else:
                out[k] = format_number(v, lang)
        elif isinstance(v, int) and not isinstance(v, bool):
            out[k] = format_number(v, lang)
        else:
            out[k] = v
    return out


def carat_options(lang: str) -> str:
    from app.pricing.suggest import CARAT_OPTIONS_SHORT
    items = [format_number(c, lang) for c in CARAT_OPTIONS_SHORT]
    if lang == "ar":
        return "، ".join(items[:-1]) + " أو " + items[-1]
    return ", ".join(items[:-1]) + " or " + items[-1]


def render(name: str, lang: str, **vars) -> str:
    """Fill a template."""
    lang = lang if lang in TEMPLATES else "en"
    return TEMPLATES[lang][name].format(**format_vars(lang, **vars))


def quote_vars(quote: Quote, lang: str, *, ref: str, piece_type: str | None, previous: Quote | None = None):
    """(template name, variables) for a quote or a re-price update."""
    lang = lang if lang in TEMPLATES else "en"
    piece = PIECES[lang].get(piece_type or "other", PIECES[lang]["other"])
    common = dict(ref=ref, piece=piece, karat=quote.karat, vat_pct=quote.vat_rate * 100, rate=quote.gold_rate_aed_per_g)
    if quote.kind is QuoteKind.EXACT:
        if previous is None:
            return "quote_exact", dict(total=quote.total_low, weight=quote.weight_low_g, **common)
        return "reprice_exact", dict(total=quote.total_low, old_total=previous.total_low, **common)
    rng = dict(total_low=quote.total_low, total_high=quote.total_high, **common)
    if previous is None:
        return "quote_range", dict(weight_low=quote.weight_low_g, weight_high=quote.weight_high_g, **rng)
    return "reprice_range", dict(old_low=previous.total_low, old_high=previous.total_high, **rng)


def quote_message(quote: Quote, lang: str, *, ref: str, piece_type: str | None, previous: Quote | None = None) -> str:
    name, vars = quote_vars(quote, lang, ref=ref, piece_type=piece_type, previous=previous)
    return render(name, lang, **vars)


QUOTE_MEANINGS = {
    "ref": "the quote reference", "piece": "the kind of piece (a word)", "karat": "the gold karat (number only)",
    "vat_pct": "the VAT percentage", "rate": "today's gold rate in AED per gram", "weight": "the piece's weight in grams",
    "weight_low": "the lowest estimated weight in grams", "weight_high": "the highest estimated weight in grams",
    "total": "the exact total price in AED including VAT", "total_low": "the lowest estimated total in AED including VAT",
    "total_high": "the highest estimated total in AED including VAT", "old_total": "the previous exact total in AED",
    "old_low": "the previous lowest estimate in AED", "old_high": "the previous highest estimate in AED",
}
QUOTE_REQUIRED = {"quote_exact": {"total"}, "quote_range": {"total_low", "total_high"},
                  "reprice_exact": {"total", "old_total"}, "reprice_range": {"total_low", "total_high", "old_low", "old_high"}}
