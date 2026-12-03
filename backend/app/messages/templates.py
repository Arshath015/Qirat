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
COLOURS = {"en": {"yellow": "yellow", "white": "white", "rose": "rose", "two_tone": "two-tone"},
           "ar": {"yellow": "أصفر", "white": "أبيض", "rose": "وردي", "two_tone": "بلونين"}}

TEMPLATES: dict[str, dict[str, str]] = {
    "en": {
        "after_quote_revising": ("I'm preparing a revised quote with that change and sending it to our jeweller. Your quote {quote} stays "
                                 "available until the new one reaches you, and nothing is ordered unless you accept a quote."),
        "after_quote_which_size": ("The {stone} in your quote is {carat} carat. Which size would you like instead: {options} carat? "
                                   "You can also type another size."),
        "after_quote_any_size": "The {stone} in your quote is {carat} carat. What size would you like instead, in carat?",
        "after_quote_no_stone": "Your quote has no sized stone to change. Which detail would you like to change instead?",
        "after_quote_what_change": ("Of course. What would you like to change: the gold karat or colour, the size, or the stone? I'll send "
                                    "the revised design to the jeweller for a new quote."),
        "after_quote_what_cheaper": ("I can have a revised quote prepared. Which would you like to change: a smaller stone, a lower gold "
                                     "karat, or no stone?"),
        "after_quote_vat": "Yes, the total on your quote includes VAT.",
        "after_quote_process": ("When you accept a quote, the order is opened with our workshop and you get a reference here. The jeweller "
                                "confirms the timing; nothing is ordered before you accept."),
        "after_quote_declined": ("No problem, nothing is ordered. Tell me anything you would like changed, or start a new request."),
        "after_quote_accept_hint": ("To confirm the order, tap Accept on the quote above. If you would like something changed first, just "
                                    "tell me."),
        "after_quote_open": ("You're welcome to ask about your quote or tell me anything you would like changed. When you're happy, tap "
                             "Accept on it."),
        "after_quote_unknown": ("I don't have confirmed information about that. Ask to talk to the jeweller and they will take it up; your "
                                "quote above stays as it is."),
        "after_quote_handover": ("I've passed that change to our jeweller, who will arrange it with you. Your quotes above stay available "
                                 "and nothing is ordered unless you accept one."),
        "after_quote_photo": ("Thank you, I've passed your photo to the jeweller to compare with your quote. Your quote above stays as it "
                              "is for now."),
        "after_quote_rejected_revision": ("Our jeweller couldn't approve that change. Your earlier quote {quote} still stands; tell me if "
                                          "you would like a different change."),
        "after_quote_earlier_withdrawn": ("The gold rate has changed, so your earlier quote {quote} is no longer available. The revised "
                                          "quote will follow once the jeweller has checked it."),
        "ack_noted": "Got it: {items}.",
        "ack_updated": "Updated: {items}.",
        "price_pending_jeweller": ("I have your details saved. I can't price this just yet, because our jeweller still has to update the "
                                   "pricing for today. Your quote will appear here once that is done and they have checked it."),
        "price_pending_again": ("Noted. Your request is still waiting for our jeweller to update today's pricing; your quote will appear "
                                "here after that."),
        "case_closed": "This request is closed. You can start a new request whenever you like.",
        "quote_already_shared": "Noted. Your quote is shown above in this chat. Tell me what you would like to change, if anything.",
        "still_waiting_on": "Noted. {question}",
        "noted_open": "Noted. Tell me if you would like to change anything, or ask to see the pieces in stock.",
        "budget_stone_over": ("At the shop's current stone rates, that stone on its own already costs more than your budget, before gold "
                              "and making charges. Tell me a smaller size any time, or carry on and the jeweller will advise."),
        "stock_browse_unpriced_intro": ("Here are pieces from our collection. Today's gold rate has not been entered yet, so where a "
                                        "price is missing the jeweller will confirm it. Which design catches your eye?"),
        "stock_browse_readonly": ("Here are pieces we have in stock, for reference. Your current request stays as it is; if you would "
                                  "rather have one of these, tell me its name."),
        "stock_reference_pick": ("I've noted that you prefer {piece}, and asked the jeweller to take it up with you. Nothing is ordered "
                                 "until you accept a quote."),
        "stock_price_pending_pick": ("Good choice: I've noted {piece}. Today's gold rate has not been entered yet, so the jeweller will "
                                     "confirm its price, and your quote will appear here. Nothing is ordered until you accept it."),
        "stock_browse_none_of_type": ("We don't have any ready-made {piece} in stock right now, so there is nothing to show for that. "
                                      "We can make one to your details."),
        "stock_browse_none_stone": ("We don't have a ready-made {piece} with {stone} in stock right now, so there is nothing to show "
                                    "for that. We can make one to your details."),
        "greeting": "Hello! Tell us about the piece you would like. You can send a photo, a description, or both.",
        "ask_piece_type": "What type of piece is it: ring, necklace, bracelet, earrings, pendant or bangle?",
        "ask_piece_type_with_tentative_karat": ("I’ve noted around {karat_value}K as a tentative preference, so I won’t treat it as final yet. "
                                               "What type of piece are you looking for: ring, necklace, bracelet, earrings, pendant or bangle?"),
        "help_unsupported": "I can't help with that here, but the jeweller can. I can price custom jewellery and show you stock pieces.",
        "help_unclear": "Sorry, I didn't catch that.",
        "clarify_question": "I want to answer that properly. Could you clarify which detail you would like to know?",
        "help_info": ("The jeweller prices your piece once you have confirmed the details, and checks every quote before it reaches you. "
                      "The price and the timeline will appear here with your quote."),
        "help_unrelated": ("I can help with the design, its details, or similar pieces in stock. The jeweller can help with anything outside those."),
        "reaction_positive": "I’m glad you like the direction. I’ll keep that preference in mind as we finish the details.",
        "reaction_negative": "Thanks for being honest. We can change the direction, and I’ll keep the current details open while we work it out.",
        "details_answer": "So far, I have {summary}. Tell me if any of that should change.",
        "confirmation_acknowledged": "Confirmed. I’ve kept the details we agreed on.",
        "budget_warning": ("I checked the updated design against your budget using our pricing engine. The current estimate is above your budget. "
                           "We can adjust the design, and the jeweller will confirm the final quote before it is shared."),
        "budget_risk": ("I checked the updated design against your budget using our pricing engine. The estimate may exceed it. "
                        "We can adjust the design, and the jeweller will confirm the final quote before it is shared."),
        "budget_stone_risk": ("The known stone component is already close to your budget based on the shop's current stone rates; gold and "
                              "making charges can add to the total. I'll check the full design against your budget once its remaining details are known."),
        "budget_fit_adjustment": ("The current estimate does not reliably fit within {budget_text}. Keeping your other stated details unchanged, "
                                  "I checked smaller centre-stone sizes. The largest standard size that fits is {suggested_carat} carat, with an estimated total of AED "
                                  "{suggested_low} to {suggested_high}, including VAT. Would you like me to change the centre stone to "
                                  "that size? I will not change it until you confirm."),
        "budget_fit_adjustment_followup": ("The estimate is above {budget_text}. The largest standard size for the centre stone that fits, while keeping your other details unchanged, "
                                           "is {suggested_carat} carat, estimated at AED {suggested_low} to {suggested_high} including VAT. Would you like me to make that change? "
                                           "I will leave the design as it is unless you confirm."),
        "budget_adjustment_what": ("No problem. What would you like to adjust instead: the centre stone, side stones, or setting? "
                                   "I will keep the current design on hold and will not prepare a quote for it unchanged."),
        "budget_adjustment_no_fit": ("I could not find a standard centre-stone size that fits your budget while keeping the other stated details unchanged. "
                                     "Which would you like to adjust instead: the centre stone, side stones, or setting? I will keep the design on hold."),
        "budget_adjustment_still_over": ("That change still leaves the estimate above your budget, so I will not prepare a quote yet. "
                                         "Which price-driving detail would you like to adjust next: centre-stone size, side stones, or gold karat?"),
        "budget_stone_size_handover": ("I’ve noted your budget of AED {budget}. The ruby and diamond sizes affect the total together, so I’ve asked our jeweller to recommend a combination within it. "
                                       "You don’t need to guess the carat sizes; the jeweller will confirm the price before we send a quote."),
        "budget_stone_size_advice_handover": ("I’ve noted your AED {budget} budget and asked the jeweller to recommend a suitable {stone} size. "
                                             "They’ll confirm the estimate with you before any quote is prepared."),
        "stone_size_reference_missing": ("There’s no reference photo attached in this chat. Please upload the photo you mean, "
                                         "or tell me the centre-stone size you prefer."),
        "budget_range_clarify": ("Just to clarify your budget: did you mean AED {budget_low} or AED {budget_high} as your maximum? "
                                 "Please choose one amount, and I will continue with the ring details."),
        "price_answer_over": ("The current pricing estimate is above your budget. We should adjust the design or ask the jeweller to review "
                              "alternatives; the final quote is shared only after approval."),
        "price_answer_risk": ("The current estimate may exceed your budget. We can adjust the design, and the jeweller will confirm the "
                              "final quote before it is shared."),
        "price_answer_within": ("The current estimate appears to fit within your budget. The jeweller still needs to confirm the final "
                                "quote before I can share a price."),
        "price_answer_pending": ("The estimate must be checked by the jeweller before I can share a final price. I can answer questions "
                                 "about the details we have so far."),
        "price_answer_clarify": ("To make sure I answer the right question: are you asking for today's gold rate per gram, or the final "
                                 "price of this specific piece? I can share recorded gold rates; the jeweller must approve a finished-piece quote."),
        "question_loop_alternate": "{intro} {question}",
        "question_loop_guard": "I may have repeated a question. I’ve asked the jeweller to step in and help you from here.",
        "price_answer_unavailable": ("I can’t give a dependable estimate yet because a price-driving detail still needs to be confirmed. "
                                     "I’ll keep gathering the details, and the jeweller will approve the final quote before it is shared."),
        "price_answer_shared": "Your jeweller-approved quote is shown above in this chat.",
        "gold_rates_current": ("Gold rates recorded by the shop (AED per gram):\n{rates_text}\nThese are gold rates, not finished jewellery "
                               "prices; rates may change."),
        "gold_rates_stale": ("Gold rates on file (may not be up to date; AED per gram):\n{rates_text}\nThese are gold rates, not finished "
                             "jewellery prices."),
        "gold_rates_demo": ("Gold rates on file (demo samples, not live market prices):\n{rates_text}\nAll amounts are AED per gram. "
                            "These are not finished jewellery prices, and market rates may change."),
        "gold_rates_unavailable": ("I don't have a recorded gold rate for {karats_text}, so I won't estimate one. The jeweller can confirm "
                                   "the latest rates."),
        "gold_rates_repeat": ("You asked again, so here is the recorded rate information:\n{rates_text}\nThese are gold rates, not finished jewellery "
                              "prices; rates may change."),
        "gold_rates_repeat_unavailable": ("I still don't have a recorded gold rate for {karats_text}, so I won't estimate one. The jeweller can confirm "
                                          "the latest rates."),
        "budget_currency_clarify": ("I noticed your budget was given in a currency other than AED. We quote in AED, so please share the approximate "
                                    "AED amount you would like me to use; I won't assume an exchange rate."),
        "karat_correction_noted": "I've updated your preference to {karat}K.",
        "process_answer": "The jeweller confirms the timeframe after reviewing the design, so I don’t want to promise a date before that.",
        "ordering_process_answer": "The ordering process is straightforward: tell me the piece and details you want, or send a photo. I can show matching stock or prepare a custom estimate; the jeweller approves the quote before it is sent.",
        "pause_ack": "Of course, take your time. I’ll leave the current question open; message me whenever you’re ready.",
        "repetition_apology": "You’re right—I repeated that question instead of responding to you. I’m sorry. I’ll pause and wait for what you’d like to do next.",
        "context_recap": "No worries. We were choosing the gold colour for your ring.",
        "ring_size_fit_answer": "I have your ring size as {size}. Whether it feels too big depends on the fit; we can check it against a ring that fits you.",
        "question_unknown": "I don’t have confirmed information about that here. The jeweller can verify it before you decide.",
        "engraving_unknown": "I don’t have confirmed information about engraving availability. The jeweller can check that for you.",
        "platinum_availability": "I can’t confirm platinum availability from the information here. The jeweller can check whether a custom platinum ring is possible.",
        "colour_options_answer": "The colour choices I can confirm here are yellow, white and rose gold. I can’t confirm another colour from the information available; the jeweller can check whether two-tone is possible.",
        "stone_substitution_answer": "I’ve noted {stone} as your centre-stone preference. I can check for matching stock; if there isn’t a suitable piece, the jeweller can review a custom design.",
        "browse_recovery_apology": "You’re right—I missed your request to browse. I’m sorry. I’ll show you the available pieces now.",
        "recorded_value_check": "I checked what I have recorded: you mentioned {karat}K earlier, and I saved that as the gold purity for this ring. If that isn’t what you intended, tell me the correct purity.",
        "second_piece_size": "I’ve confirmed the first ring in size {size} and noted a second ring for your partner. What size should I use for the second ring?",
        "carat_comparison_offer": "I’ll keep the {carat}-carat stone as the working choice. The jeweller can check whether a smaller stone changes the estimate; I won’t change it without your confirmation.",
        "details_not_ready": "I’m still gathering the specifications. I’ll check the details with you before a quote is prepared.",
        "options_answer": "We can look at similar ready-made pieces or continue with a custom design based on what you’ve asked for.",
        "help_choice_explain": ("A stock piece is ready-made and priced exactly. A custom piece is made to your exact spec, and its price is an "
                                "estimate that the jeweller confirms. Which would you like: stock options, a custom quote, or both?"),
        "help_more_options": ("Those are the closest pieces we have in stock. If none of them is right, tap None of these and I will "
                              "prepare a custom piece for you, or tap Talk to the jeweller."),
        "stock_none_after_change": ("We don't have a similar piece matching {change} in stock, so I'll prepare it as a custom piece. "
                                    "I'll ask just a few more questions."),
        "stock_none_for_choice": ("I couldn't find suitable priced pieces in stock from what you've shared. We can continue with a custom design."),
        "stock_none_under_budget": "I couldn't find a matching in-stock piece within your budget. I can help adjust the design or prepare a custom quote.",
        "stock_browse_unavailable": "I can't display stock cards at this stage, so I haven't shown any. Your current request is unchanged.",
        "stock_browse_no_results": ("I couldn't find any priced, in-stock pieces matching what you've shared, so no cards were shown. "
                                    "We can continue with a custom design or adjust the request."),
        "stock_browse_mismatch": ("These alternatives do not fully match every preference you shared, including {mismatch}. "
                                  "I have kept them visible as comparison options only, not as exact matches."),
        "stock_filter_already_applied": ("The pieces shown are already {stone} rings. Choose one, or ask me to show more options."),
        "stock_not_satisfied_more": ("I understand these may not be quite right. Would you like me to show more options that still match your request?"),
        "stock_not_satisfied_no_more": ("I understand these aren't quite right. I've shown all the options I found that match your request. "
                                        "Would you like to adjust the style, gold colour, or budget?"),
        "stock_more_keep": "Of course. Take your time with these. Tell me which one you prefer, or what you'd like to change.",
        "stock_custom_restored": "I’ll use the custom estimate instead. The updated version is back with the jeweller for approval.",
        "stock_piece_switched": "I’ve switched to the stock piece you chose. Its exact quote is with the jeweller for approval.",
        "pick_confirm": ("Nice choice. The {piece} is {karat}K {colour} gold, AED {total} (exact price, VAT included). "
                         "Would you like me to send it to the jeweller for approval?"),
        "stock_choice_number_clarify": ("I'm not sure what the number means here. Please choose Stock options, Custom quote, or Both; "
                                        "I won't choose for you."),
        "stock_choice_quantity_clarify": ("I understand you want {count} pieces. Would you like stock options, a custom quote, or both? "
                                          "I won't prepare a quote for a single piece."),
        "pick_number_clarify": ("Just to check: do you mean the {ordinal} option, or {number} pieces? If you mean pieces, tell me which option. "
                                "I won't send anything until this is clear."),
        "pick_number_clarify_selected": ("Just to check: do you mean {number} of the {piece} you chose, or switch to the {ordinal} option? "
                                         "I won't send anything until this is clear."),
        "pick_quantity_choose_piece": ("Understood: you want {count} pieces. Which stock option should I ask the jeweller about? Tap a piece below. "
                                       "I won't send a quote until the jeweller confirms the total."),
        "pick_quantity_handover": ("Understood: you want {count} of the {piece}. Stock prices here are for one piece, so I have not sent a quote. "
                                   "I've asked the jeweller to confirm availability and the total."),
        "quantity_confirm_clear": ("Just to check: by “{count} of them,” do you mean {count} complete copies of this {piece} design, "
                                   "rather than {count} side stones? I haven't sent anything to the jeweller yet."),
        "quantity_confirm_readback": ("I understand you want {count} complete copies of this {piece} design. Is that right? "
                                      "I won't send the request to the jeweller until you confirm."),
        "quantity_target_clarify": ("No problem. What did you mean by {count}: complete copies of this {piece}, or a count of the stones? "
                                    "I’ll leave the design and approval request unchanged until you clarify."),
        "multi_order_confirm": ("Just to confirm: you want {count} rings in the same design, one in size {size_a} and one in size {size_b}. "
                                "Is that right? I won't prepare a single-ring quote."),
        "multi_order_correct": "No problem. Tell me the number of rings and the size for each; I’ll keep this request on hold until that is clear.",
        "multiple_values_clarify": ("I heard more than one value for {field}. Are those meant for separate pieces, "
                                    "or which single value should I use?"),
        "multiple_size_clarify": "I heard different sizes for the same ring. Which size should I use?",
        "two_karat_pieces_handover": ("I’ve recorded two separate pieces, one in {karat_a}K and one in {karat_b}K. I’ve asked the "
                                      "jeweller to quote them; no single-piece quote has been prepared."),
        "multi_order_handover": ("I’ve recorded {count} rings in this design, one size {size_a} and one size {size_b}. I’ve asked the jeweller to quote "
                                 "both together; no single-ring quote has been prepared."),
        "stone_type_photo": ("No problem—the photo can guide the design, but I can’t confidently identify the stone type from the image alone. "
                             "Tell me your preference if you have one; otherwise the jeweller can identify it before pricing."),
        "stone_type_handover": ("I can’t safely identify the stone from the photo alone, so I’ve asked the jeweller to review it before pricing. "
                                "I won’t guess the stone type."),
        "pick_change_what": ("Yes, I can customize this piece. What would you like changed, such as the stones, their number or placement, "
                             "or the setting?"),
        "pick_customization_count_clarify": ("Yes, I can customize the {piece}. You mentioned {count} small rubies on both sides. "
                                             "Did you mean {count} in total, or {count} on each side?"),
        "custom_design_handover": ("I’ve noted your requested changes to the {piece} and asked the jeweller to review the design and prepare an estimate. "
                                   "The original stock piece will not be sent for approval as-is."),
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
        "ask_karat": "To continue with your design, which gold karat would you prefer: {karat_options}?",
        "ask_karat_after_rates": "Once you've had a chance to review the rates, which karat would you prefer for your piece?",
        "ask_karat_clarify": "You mentioned {karat_options}. Should I use one of these for this piece, or are they for two separate pieces?",
        "photo_seen_both": ("Thanks for the photo. I can see {metal} metal and about {count} small stones. I will use it as your reference "
                            "and the jeweller will check the details."),
        "photo_seen_metal": "Thanks for the photo. I can see {metal} metal. I will use it as your reference and the jeweller will check the details.",
        "photo_seen_stones": ("Thanks for the photo. I can see about {count} small stones. I will use it as your reference and the jeweller "
                              "will check the details."),
        "readback": ("Before I prepare your quote, let me check I have this right: {summary}. Is that all correct, "
                            "or would you like to change something?"),
        "readback_budget": ("Before I prepare your quote, let me check I have this right: {summary}, with a budget of AED {budget}{budget_scope}. "
                                   "Is that all correct, and is the budget fixed or is there some room?"),
        "readback_b": "Let me make sure I have this right before I prepare your quote: {summary}. Is everything correct, or would you like to change something?",
        "readback_c": "Here is what I have so far: {summary}. Is that all correct, or would you like to change something?",
        "readback_budget_b": ("Let me make sure I have this right before I prepare your quote: {summary}, with a budget of AED {budget}{budget_scope}. "
                              "Is everything correct, and is the budget fixed or is there some room?"),
        "readback_budget_c": "Here is what I have so far: {summary}, with a budget of AED {budget}{budget_scope}. Is that all correct, and is the budget fixed or flexible?",
        "readback_change": "Of course. What would you like to change?",
        "ask_stone_carat_clarify": "We can make the {stone} in either size. You mentioned {carat_options} carat: which one would you like?",
        "ask_colour": "Which gold colour would you like: yellow, white or rose?",
        "ask_size_ring": "What is your ring size? If you are not sure, tap \"Help me find my size\".",
        "ask_size_bangle": "What is your bangle size, in inches? If you are not sure, tap \"Help me find my size\".",
        "ask_size_length": "What length would you like, in centimetres?",
        "ask_size_clarify": "You mentioned more than one size ({size_options}). Which one should we make it?",
        "ask_stone_type": "Which stone is the centre stone: diamond, ruby, sapphire, emerald or something else?",
        "ask_stone_type_choice": ("I see {stone_a} and {stone_b} mentioned. Which would you like as the centre stone? "
                                  "You can also tell me if you want both."),
        "ask_stone_type_both_clarify": ("I heard both a {stone_a} and a {stone_b}. Would you like both in the ring, or only one "
                                        "as the centre stone?"),
        "multiple_stone_options_handover": ("I’ve noted that you’re considering both {stone_a} and {stone_b}. I’ve asked the jeweller "
                                            "to confirm their placement and sizes before any quote is prepared."),
        "stone_price_comparison_handover": ("The price difference depends on stone size, quality and setting, so I can’t give a reliable figure yet. "
                                             "I’ve noted your AED {budget} budget and asked the jeweller to compare {stone_a} and {stone_b} options within it "
                                             "before preparing a quote."),
        "ask_stone_carat": "What size would you like for the {stone}, in carat? Common sizes are {carat_options}.",
        "ask_stone_carat_fit": ("To keep your piece around AED {budget}, a {stone} of about {suggested_carat} carat would fit, "
                                "at an estimated AED {suggested_low} to AED {suggested_high}. Would you like that size, or a different one?"),
        "ask_stone_carat_fit_unsure": ("Understood—you’d like guidance rather than guessing. To keep the {stone} within AED {budget}, "
                                       "our current estimate suggests about {suggested_carat} carat, at AED {suggested_low} to "
                                       "AED {suggested_high}. Would you like me to use that as a starting point, or ask the jeweller "
                                       "to recommend a size?"),
        "ask_budget": "Do you have a budget in mind?",
        "ask_stock_choice": ("We have some similar pieces in stock, or we can make this to your exact spec. "
                             "Would you like to see the stock options, a custom quote, or both?"),
        "stock_choice_size_noted": "Thanks, I’ve noted your ring size.",
        "stock_choice_weight_noted": "Thanks, I’ve noted an approximate target weight of {weight} g.",
        "uk_ring_size_clarify": "I can’t reliably convert UK letter ring sizes. Could you share the equivalent US or EU size?",
        "stone_carat_range_noted": "I’ve noted an approximate centre-stone size of {carat_low}–{carat_high} carats.",
        "stock_note_karat": ("Please note: none of these pieces is {karat_value}K. The closest we have are {stock_karats} gold. "
                             "We can make a custom piece in {karat_value}K."),
        "stock_note_colour": ("Please note: none of these pieces is {colour} gold. The closest we have are {stock_colours} gold. "
                              "We can make a custom piece in {colour} gold."),
        "stock_note_carat": ("Please note: none of these pieces has a {carat_value} carat {stone}. The closest we have are about {stock_carats} "
                             "carat. We can make a custom piece with a {carat_value} carat {stone}."),
        "stock_note_combination": ("Please note: none of these pieces is {karat_value}K {colour} gold, as you asked. These are the "
                                   "closest we have in stock, and we can also make a custom piece exactly to your choice."),
        "stock_note_both": ("Please note: none of these pieces is {karat_value}K {colour} gold, as you asked. The closest we have are "
                            "{stock_karats} {stock_colours} gold. We can make a custom piece exactly to your spec."),
        "order_confirmed": ("Thank you, your order is confirmed. Your reference is {ref}. Our workshop will start on your piece "
                            "and we will keep you updated here."),
        "order_ready": "Good news: your piece is ready. Your reference is {ref}. We will be in touch about collection or delivery.",
        "order_delivered": "Your piece has been handed over. Thank you for choosing us. Your reference was {ref}.",
        "stock_options_intro": "Here are the closest pieces we have in stock that match your request, each at its exact price. Which one would you like?",
        "stock_options_more_intro": ("Here are the closest pieces we have in stock, each at its exact price. I have more matching options if you'd like to browse; "
                                     "choose one or ask me to show more."),
        "stock_browse_intro": ("Here are some pieces from our collection, across the available gold colours, each at its exact price. "
                               "Which design catches your eye? If you have a colour preference, tell me and I can narrow the options."),
        "stock_browse_more_intro": ("Here are some pieces from our collection, each at its exact price, and there are more to see. "
                                    "Which design catches your eye? If you have a colour preference, tell me and I can narrow the options."),
        "no_more_stock_options": ("That's all the matching pieces I found in stock for this search. I can narrow the style or gold colour, or help with a custom design. "
                                  "Would you like to choose one of these or change what you're looking for?"),
        "bundle_intro": ("Our jeweller approved both options for you: a piece made to your exact spec, and a piece from our stock. "
                         "Please accept the one you prefer."),
        "bundle_rejected": ("The jeweller couldn't approve either option. Would you like to adjust the design or request a new estimate?"),
        "bundle_intro_karats": ("Our jeweller approved both options for you: the same piece in two different karats. "
                                "Please accept the one you prefer."),
        "bundle_acceptance_recorded": "Understood. I’ve recorded your choice of the {option} option.",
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
        "followup_proceed": "Understood. I’ve shared your decision with the jeweller. They will review the request before any quote is sent.",
        "followup_declined": "Understood. I’ve closed this request. No quote will be sent.",
        "followup_clarify": "Just to make sure I understand, would you like to continue with the current request, make a change, or stop?",
        "followup_question_handover": "I’ve noted your question and shared it with the jeweller. Would you like to continue with the current request, make a change, or stop?",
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
        "after_quote_revising": "أجهّز عرضاً معدلاً بهذا التغيير وأرسله إلى الصائغ. يبقى عرضك {quote} متاحاً حتى يصلك العرض الجديد، ولا يُطلب شيء قبل قبولك عرضاً.",
        "after_quote_which_size": "حجر {stone} في عرضك بوزن {carat} قيراط. أي مقاس تريد بدلاً منه: {options} قيراط؟ ويمكنك كتابة مقاس آخر.",
        "after_quote_any_size": "حجر {stone} في عرضك بوزن {carat} قيراط. ما المقاس الذي تريده بدلاً منه بالقيراط؟",
        "after_quote_no_stone": "لا يوجد في عرضك حجر محدد الوزن لتغييره. ما التفصيل الذي تود تغييره؟",
        "after_quote_what_change": "بكل تأكيد. ماذا تود أن تغيّر: عيار الذهب أو لونه، أو المقاس، أو الحجر؟ سأرسل التصميم المعدل إلى الصائغ لعرض جديد.",
        "after_quote_what_cheaper": "يمكنني طلب عرض معدل. ماذا تود أن تغيّر: حجراً أصغر، أم عيار ذهب أقل، أم بدون حجر؟",
        "after_quote_vat": "نعم، الإجمالي في عرضك يشمل ضريبة القيمة المضافة.",
        "after_quote_process": "عند قبولك العرض يُفتح الطلب في الورشة ويصلك رقم مرجعي هنا. يؤكد الصائغ المدة، ولا يُطلب شيء قبل قبولك.",
        "after_quote_declined": "لا مشكلة، لم يُطلب شيء. أخبرني بما تود تغييره، أو ابدأ طلباً جديداً.",
        "after_quote_accept_hint": "لتأكيد الطلب اضغط قبول العرض في الأعلى. وإن أردت تغيير شيء أولاً فأخبرني.",
        "after_quote_open": "يمكنك السؤال عن عرضك أو إخباري بما تود تغييره، وعند رضاك اضغط قبول العرض.",
        "after_quote_unknown": "لا تتوفر لدي معلومة مؤكدة عن ذلك. اطلب التحدث مع الصائغ وسيتابعك، ويبقى عرضك كما هو.",
        "after_quote_handover": "نقلت طلب التغيير إلى الصائغ وسيرتبه معك. تبقى عروضك متاحة ولا يُطلب شيء قبل قبولك أحدها.",
        "after_quote_photo": "شكراً، أرسلت صورتك إلى الصائغ لمقارنتها بعرضك، ويبقى العرض كما هو حالياً.",
        "after_quote_rejected_revision": "لم يتمكن الصائغ من اعتماد هذا التغيير. يبقى عرضك السابق {quote} قائماً، وأخبرني إن أردت تغييراً آخر.",
        "after_quote_earlier_withdrawn": "تغير سعر الذهب، لذا لم يعد عرضك السابق {quote} متاحاً. سيصلك العرض المعدل بعد مراجعة الصائغ.",
        "ack_noted": "تم تسجيل: {items}.",
        "ack_updated": "تم التحديث: {items}.",
        "price_pending_jeweller": ("حفظت تفاصيل طلبك. لا يمكنني تسعيره الآن لأن على الصائغ تحديث أسعار اليوم أولاً. "
                                   "سيظهر عرض السعر هنا بعد ذلك وبعد مراجعته."),
        "price_pending_again": "تم. طلبك ما زال بانتظار تحديث أسعار اليوم من الصائغ، وسيظهر عرض السعر هنا بعد ذلك.",
        "case_closed": "تم إغلاق هذا الطلب. يمكنك بدء طلب جديد متى شئت.",
        "quote_already_shared": "تم. عرض السعر ظاهر أعلاه في هذه المحادثة. أخبرني إن أردت تغيير أي شيء.",
        "still_waiting_on": "تم. {question}",
        "noted_open": "تم. أخبرني إن أردت تغيير أي شيء، أو اطلب رؤية القطع المتوفرة.",
        "budget_stone_over": ("وفق أسعار الأحجار الحالية لدى المحل، تكلفة هذا الحجر وحده تتجاوز ميزانيتك قبل الذهب والمصنعية. "
                              "أخبرني بمقاس أصغر في أي وقت، أو نكمل وسينصحك الصائغ."),
        "stock_browse_unpriced_intro": ("إليك قطعاً من مجموعتنا. لم يُدخل سعر الذهب لليوم بعد، لذا سيؤكد الصائغ السعر حيث لا يظهر. "
                                        "أي تصميم يعجبك؟"),
        "stock_browse_readonly": "إليك القطع المتوفرة لدينا للاطلاع. طلبك الحالي لم يتغير، وإن فضّلت إحداها فأخبرني باسمها.",
        "stock_reference_pick": "سجلت أنك تفضل {piece} وطلبت من الصائغ متابعتك بشأنها. لا يُطلب شيء قبل قبولك عرض السعر.",
        "stock_price_pending_pick": ("اختيار جميل: سجلت {piece}. لم يُدخل سعر الذهب لليوم بعد، لذا سيؤكد الصائغ سعرها وسيظهر عرض "
                                     "السعر هنا. لا يُطلب شيء قبل قبولك."),
        "stock_browse_none_of_type": "لا تتوفر لدينا حالياً قطع جاهزة من نوع {piece}، لذا لا يوجد ما أعرضه. يمكننا تصنيعها حسب تفاصيلك.",
        "stock_browse_none_stone": "لا يتوفر لدينا حالياً {piece} جاهز بحجر {stone}، لذا لا يوجد ما أعرضه. يمكننا تصنيعه حسب تفاصيلك.",
        "greeting": "أهلاً بك! أخبرنا عن القطعة التي تريدها. يمكنك إرسال صورة أو وصف أو كليهما.",
        "ask_piece_type": "ما نوع القطعة: خاتم أو عقد أو سوار أو أقراط أو دلاية أو إسورة؟",
        "ask_piece_type_with_tentative_karat": ("سجلت عيار {karat_value} كتفضيل مبدئي، لذلك لن أعتمده كقرار نهائي. "
                                               "ما نوع القطعة التي تبحث عنها: خاتم أو عقد أو سوار أو أقراط أو دلاية أو إسورة؟"),
        "help_unsupported": "لا أستطيع المساعدة في ذلك هنا، لكن الصائغ يستطيع. يمكنني تسعير المجوهرات المصممة حسب الطلب وعرض القطع المتوفرة.",
        "help_unclear": "عذراً، لم أفهم ذلك.",
        "clarify_question": "أريد أن أجيبك بدقة. هل يمكنك توضيح المعلومة التي تريد معرفتها؟",
        "help_info": "يسعّر الصائغ قطعتك بعد أن تؤكد التفاصيل، ويراجع كل عرض قبل أن يصلك. سيظهر السعر والمدة هنا مع عرضك.",
        "help_unrelated": "أستطيع مساعدتك في التصميم وتفاصيله أو في استعراض القطع المتوفرة. ويمكن للصائغ مساعدتك في الأمور الأخرى.",
        "reaction_positive": "يسعدني أن الاتجاه يعجبك. سأضع هذا التفضيل في الحسبان ونحن نكمل التفاصيل.",
        "reaction_negative": "شكراً لصراحتك. يمكننا تغيير الاتجاه، وسأبقي التفاصيل الحالية مفتوحة حتى نصل لما يناسبك.",
        "details_answer": "حتى الآن، لدي {summary}. أخبرني إن كنت تريد تغيير أي منها.",
        "confirmation_acknowledged": "تم التأكيد. احتفظت بالتفاصيل التي اتفقنا عليها.",
        "budget_warning": "راجعت التصميم بعد التعديل مقارنة بميزانيتك باستخدام محرك التسعير. التقدير الحالي أعلى منها. يمكننا تعديل التصميم، وسيؤكد الصائغ السعر النهائي قبل مشاركته.",
        "budget_risk": "راجعت التصميم بعد التعديل مقارنة بميزانيتك باستخدام محرك التسعير. قد يتجاوز التقدير ميزانيتك. يمكننا تعديل التصميم، وسيؤكد الصائغ السعر النهائي قبل مشاركته.",
        "budget_stone_risk": "مكوّن الحجر المعروف يقترب من ميزانيتك وفق أسعار الأحجار الحالية لدى المحل؛ وقد تُضاف تكلفة الذهب والمصنعية. سأراجع التصميم كاملاً مقابل ميزانيتك بعد معرفة بقية التفاصيل.",
        "budget_fit_adjustment": "التقدير الحالي لا يقع بشكل موثوق ضمن ميزانيتك {budget_text}. مع إبقاء بقية التفاصيل التي ذكرتها كما هي، تحققت من أحجام أصغر للحجر الرئيسي. أكبر حجم قياسي يناسب الميزانية هو {suggested_carat} قيراط، والتكلفة التقديرية من {suggested_low} إلى {suggested_high} درهم شاملة الضريبة. هل ترغب أن أغيّر حجم الحجر الرئيسي إلى هذا المقاس؟ لن أغيّره قبل تأكيدك.",
        "budget_fit_adjustment_followup": "التقدير أعلى من {budget_text}. أكبر حجم قياسي للحجر المركزي يناسب الميزانية مع الحفاظ على التفاصيل الأخرى هو {suggested_carat} قيراط، بتقدير من {suggested_low} إلى {suggested_high} درهم شامل الضريبة. هل ترغب أن أجري هذا التغيير؟ سأبقي التصميم كما هو ما لم تؤكد.",
        "budget_adjustment_what": "لا مشكلة. ما الذي ترغب في تعديله بدلاً من ذلك: الحجر الرئيسي أم الأحجار الجانبية أم التصميم؟ سأبقي التصميم الحالي معلقاً ولن أجهز عرض سعر له كما هو.",
        "budget_adjustment_no_fit": "لم أجد حجماً قياسياً للحجر الرئيسي يناسب ميزانيتك مع إبقاء بقية التفاصيل كما هي. ما الذي ترغب في تعديله بدلاً من ذلك: الحجر الرئيسي أم الأحجار الجانبية أم التصميم؟ سأبقي التصميم معلقاً.",
        "budget_adjustment_still_over": "ما زال التقدير يتجاوز ميزانيتك بعد هذا التعديل، لذلك لن أجهز عرض سعر بعد. ما التفاصيل المؤثرة في السعر التي ترغب بتعديلها تالياً: حجم الحجر الرئيسي أم الأحجار الجانبية أم عيار الذهب؟",
        "budget_stone_size_handover": "سجلت ميزانيتك البالغة {budget} درهم. يؤثر حجم الياقوت والألماس معاً في السعر الإجمالي، لذا طلبت من الصائغ اقتراح أحجام مناسبة لها. لا داعي لتخمين أحجام القيراط؛ سيؤكد الصائغ السعر قبل إرسال عرض السعر.",
        "budget_stone_size_advice_handover": "سجلت ميزانيتك البالغة {budget} درهم وطلبت من الصائغ اقتراح حجم مناسب من {stone}. سيؤكد لك التقدير قبل إعداد أي عرض سعر.",
        "stone_size_reference_missing": "لا توجد صورة مرجعية مرفقة في هذه المحادثة. يرجى رفع الصورة التي تقصدها أو إخباري بحجم الحجر المركزي الذي تفضله.",
        "budget_range_clarify": "للتأكد من ميزانيتك: هل تقصد {budget_low} درهم أم {budget_high} درهم كحد أقصى؟ اختر مبلغاً واحداً وسأتابع تفاصيل الخاتم.",
        "price_answer_over": "التقدير الحالي أعلى من ميزانيتك. يمكننا تعديل التصميم أو طلب مراجعة خيارات أخرى من الصائغ؛ ولا يُشارك السعر النهائي قبل الموافقة عليه.",
        "price_answer_risk": "قد يتجاوز التقدير الحالي ميزانيتك. يمكننا تعديل التصميم، وسيؤكد الصائغ السعر النهائي قبل مشاركته.",
        "price_answer_within": "يبدو أن التقدير الحالي ضمن ميزانيتك. مع ذلك، يحتاج الصائغ إلى تأكيد عرض السعر النهائي قبل أن أشاركه معك.",
        "price_answer_pending": "يحتاج الصائغ إلى مراجعة التقدير قبل أن أشارك السعر النهائي. ويمكنني الإجابة عن أسئلتك حول التفاصيل التي لدينا.",
        "price_answer_clarify": "لأجيبك بدقة: هل تسأل عن سعر الذهب اليوم للغرام، أم عن السعر النهائي لهذه القطعة تحديداً؟ يمكنني مشاركة أسعار الذهب المسجلة، أما عرض سعر القطعة فيحتاج إلى موافقة الصائغ.",
        "question_loop_alternate": "{intro} {question}",
        "question_loop_guard": "ربما كررت عليك سؤالاً. طلبت من الصائغ متابعة المحادثة ومساعدتك.",
        "price_answer_unavailable": "لا أستطيع إعطاء تقدير موثوق بعد، لأن هناك تفصيلاً يؤثر في السعر يحتاج إلى تأكيد. سأكمل جمع التفاصيل، ثم يراجع الصائغ عرض السعر قبل مشاركته.",
        "price_answer_shared": "عرض السعر الذي وافق عليه الصائغ ظاهر أعلاه في هذه المحادثة.",
        "gold_rates_current": "أسعار الذهب المسجلة لدى المحل (بالدرهم للغرام):\n{rates_text}\nهذه أسعار الذهب وليست أسعار المجوهرات النهائية، وقد تتغير.",
        "gold_rates_stale": "أسعار الذهب المسجلة (قد لا تكون محدثة؛ بالدرهم للغرام):\n{rates_text}\nهذه أسعار الذهب وليست أسعار المجوهرات النهائية.",
        "gold_rates_demo": "الأسعار المسجلة عينات تجريبية وليست أسعاراً مباشرة للسوق:\n{rates_text}\nجميع المبالغ بالدرهم للغرام، وهي ليست أسعار المجوهرات النهائية. وقد تتغير أسعار السوق.",
        "gold_rates_unavailable": "لا يوجد لدي سعر ذهب مسجل لـ {karats_text}، ولن أقدّر سعراً من عندي. يمكن للصائغ تأكيد أحدث الأسعار.",
        "gold_rates_repeat": "سأجيبك مرة أخرى بمعلومات الأسعار المسجلة:\n{rates_text}\nهذه أسعار الذهب وليست أسعار المجوهرات النهائية، وقد تتغير.",
        "gold_rates_repeat_unavailable": "ما زال لا يوجد لدي سعر ذهب مسجل لـ {karats_text}، ولن أقدّر سعراً من عندي. يمكن للصائغ تأكيد أحدث الأسعار.",
        "budget_currency_clarify": "لاحظت أن الميزانية ذُكرت بعملة غير الدرهم الإماراتي. نعرض الأسعار بالدرهم، لذا يرجى ذكر المبلغ التقريبي بالدرهم الذي تريد اعتماده؛ لن أفترض سعر صرف.",
        "karat_correction_noted": "حدّثت تفضيلك إلى عيار {karat}.",
        "process_answer": "يؤكد الصائغ المدة بعد مراجعة التصميم، لذلك لا أريد أن أعدك بموعد قبل ذلك.",
        "ordering_process_answer": "عملية الطلب بسيطة: أخبرني بالقطعة وتفاصيلها أو أرسل صورة. يمكنني عرض القطع المتوفرة أو إعداد تقدير مخصص؛ ويعتمد الصائغ عرض السعر قبل إرساله.",
        "pause_ack": "بالطبع، خذ وقتك. سأترك السؤال الحالي مفتوحاً، وأكمل معك عندما تكون مستعداً.",
        "repetition_apology": "معك حق، كررت السؤال بدلاً من الرد عليك. أعتذر؛ سأتوقف هنا وأنتظر ما ترغب في فعله.",
        "context_recap": "لا بأس. كنا نختار لون الذهب المناسب لخاتمك.",
        "ring_size_fit_answer": "سجلت مقاس خاتمك {size}. يعتمد شعورك بأنه كبير على مدى ملاءمته؛ ويمكننا مقارنته بخاتم يناسبك.",
        "question_unknown": "ليس لدي معلومات مؤكدة عن ذلك هنا. يمكن للصائغ التحقق منه قبل أن تقرر.",
        "engraving_unknown": "ليس لدي معلومات مؤكدة عن توفر النقش. يمكن للصائغ التحقق من ذلك لك.",
        "platinum_availability": "لا أستطيع تأكيد توفر البلاتين من المعلومات الموجودة هنا. يمكن للصائغ التحقق من إمكانية صنع خاتم مخصص من البلاتين.",
        "colour_options_answer": "خيارات اللون التي أستطيع تأكيدها هنا هي الذهب الأصفر والأبيض والوردي. لا أستطيع تأكيد لون آخر من المعلومات المتاحة؛ ويمكن للصائغ التحقق من إمكانية صنعه بلونين.",
        "stone_substitution_answer": "سجلت {stone} كتفضيلك للحجر المركزي. يمكنني التحقق من القطع المتوفرة التي تناسبه؛ وإذا لم توجد قطعة مناسبة، يمكن للصائغ مراجعة تصميم مخصص.",
        "browse_recovery_apology": "معك حق، لم أستجب لطلبك باستعراض المجموعة. أعتذر؛ سأعرض لك القطع المتوفرة الآن.",
        "recorded_value_check": "راجعت ما سجلته: ذكرت عيار {karat} قيراطاً في رسالة سابقة، وسجلته كعيار الذهب لهذا الخاتم. إذا لم يكن هذا ما قصدته، أخبرني بالعيار الصحيح.",
        "second_piece_size": "أكدت مقاس الخاتم الأول {size} وسجلت طلب خاتم ثانٍ لشريكك. ما المقاس الذي أستخدمه للخاتم الثاني؟",
        "carat_comparison_offer": "سأبقي حجر {carat} قيراط كخيار مبدئي. يمكن للصائغ التحقق مما إذا كان الحجر الأصغر يغيّر التقدير؛ ولن أغيره دون موافقتك.",
        "details_not_ready": "ما زلت أجمع المواصفات. سأراجع التفاصيل معك قبل تجهيز عرض السعر.",
        "options_answer": "يمكننا استعراض قطع جاهزة مشابهة أو متابعة تصميم مخصص حسب ما طلبته.",
        "help_choice_explain": ("القطعة الجاهزة مصنوعة مسبقاً وسعرها نهائي. القطعة المخصصة تُصنع حسب مواصفاتك وسعرها تقديري يؤكده الصائغ. "
                                "ماذا تفضل: خيارات المخزون أم عرض مخصص أم الاثنين؟"),
        "help_more_options": "هذه أقرب القطع المتوفرة لدينا. إن لم تناسبك أي منها فاختر لا شيء منها وسأجهّز لك قطعة مخصصة، أو تحدث مع الصائغ.",
        "stock_none_after_change": "لا تتوفر لدينا قطعة مشابهة تطابق {change} في المخزون، لذا سأجهّز لك قطعة مخصصة وأسألك بضعة أسئلة فقط.",
        "stock_none_for_choice": "لم أجد قطعاً مناسبة ومُسعّرة في المخزون بناءً على ما ذكرته. يمكننا متابعة تصميم مخصص.",
        "stock_none_under_budget": "لم أجد قطعة مطابقة في المخزون ضمن ميزانيتك. يمكنني مساعدتك في تعديل التصميم أو إعداد عرض مخصص.",
        "stock_browse_unavailable": "لا يمكنني عرض بطاقات المخزون في هذه المرحلة، لذلك لم أعرض أي قطع. طلبك الحالي لم يتغير.",
        "stock_browse_no_results": "لم أجد قطعاً متوفرة ومُسعّرة تطابق ما ذكرته، لذلك لم أعرض بطاقات. يمكننا متابعة التصميم المخصص أو تعديل الطلب.",
        "stock_browse_mismatch": "هذه البدائل لا تطابق كل تفضيلاتك، ومنها {mismatch}. أعرضها للمقارنة فقط وليست تطابقات كاملة.",
        "stock_filter_already_applied": "القطع المعروضة هي بالفعل خواتم {stone}. اختر واحدة، أو اطلب عرض خيارات أخرى.",
        "stock_not_satisfied_more": "أتفهم ذلك، قد لا تكون هذه الخيارات مناسبة تماماً. هل ترغب أن أعرض لك خيارات أخرى تطابق طلبك؟",
        "stock_not_satisfied_no_more": "أتفهم ذلك. لقد عرضت كل الخيارات التي وجدتها وتطابق طلبك. هل ترغب في تعديل التصميم أو لون الذهب أو الميزانية؟",
        "stock_more_keep": "بالطبع، خذ وقتك. أخبرني أي قطعة تفضل أو ما الذي ترغب في تغييره.",
        "stock_custom_restored": "سأستخدم تقدير القطعة المصممة حسب الطلب بدلاً من ذلك. أعدت النسخة المحدّثة إلى الصائغ للمراجعة والموافقة.",
        "stock_piece_switched": "حوّلت الطلب إلى القطعة الجاهزة التي اخترتها. عرضها الدقيق لدى الصائغ للمراجعة والموافقة.",
        "pick_confirm": "اختيار جميل. {piece} من ذهب {colour} عيار {karat}، بسعر {total} درهم (السعر نهائي شامل الضريبة). هل ترغب أن أرسلها إلى الصائغ للموافقة؟",
        "stock_choice_number_clarify": "لم أفهم المقصود بالرقم. اختر خيارات المخزون أو عرضاً مخصصاً أو كليهما؛ لن أختار نيابةً عنك.",
        "stock_choice_quantity_clarify": "فهمت أنك تريد {count} قطع. هل تريد خيارات المخزون أم عرضاً مخصصاً أم كليهما؟ لن أجهّز عرضاً لقطعة واحدة.",
        "pick_number_clarify": "للتأكد: هل تقصد الخيار {ordinal} أم {number} قطع؟ إذا كنت تقصد العدد، أخبرني أي خيار تريد. لن أرسل شيئاً قبل أن يتضح ذلك.",
        "pick_number_clarify_selected": "للتأكد: هل تريد {number} من {piece} التي اخترتها، أم تريد التبديل إلى الخيار {ordinal}؟ لن أرسل شيئاً قبل أن يتضح ذلك.",
        "pick_quantity_choose_piece": "فهمت أنك تريد {count} قطع. أي قطعة من خيارات المخزون تريد؟ اضغط على القطعة أدناه. لن أرسل عرضاً قبل أن يؤكد الصائغ الإجمالي.",
        "pick_quantity_handover": "فهمت أنك تريد {count} من {piece}. أسعار المخزون هنا لقطعة واحدة، لذلك لم أرسل عرضاً. طلبت من الصائغ تأكيد التوفر والإجمالي.",
        "quantity_confirm_clear": "للتأكد: عندما قلت «{count} منها»، هل تقصد {count} قطع كاملة من تصميم {piece}، وليس {count} من الأحجار الجانبية؟ لم أرسل أي طلب للصائغ بعد.",
        "quantity_confirm_readback": "فهمت أنك تريد {count} قطع كاملة من تصميم {piece}. هل هذا صحيح؟ لن أرسل الطلب للصائغ قبل تأكيدك.",
        "quantity_target_clarify": "لا مشكلة. ماذا تقصد بـ{count}: قطع كاملة من تصميم {piece} أم عدد الأحجار؟ سأبقي التصميم وطلب الموافقة كما هما حتى توضح المقصود.",
        "multi_order_confirm": "للتأكد: تريد {count} من الخواتم من التصميم نفسه، أحدها مقاس {size_a} والآخر مقاس {size_b}. هل هذا صحيح؟ لن أجهّز عرضاً لخاتم واحد فقط.",
        "multi_order_correct": "لا مشكلة. أخبرني بعدد الخواتم ومقاس كل واحد؛ سأبقي الطلب معلقاً حتى تتضح التفاصيل.",
        "multiple_values_clarify": "وصلني أكثر من اختيار لـ{field}. هل تقصد قطعاً منفصلة، أم أي قيمة واحدة تريدني أن أعتمد؟",
        "multiple_size_clarify": "وصلني مقاسان مختلفان للخاتم نفسه. أي مقاس تريدني أن أعتمد؟",
        "two_karat_pieces_handover": "سجلت طلبك لقطعتين منفصلتين، إحداهما عيار {karat_a} والأخرى عيار {karat_b}. طلبت من الصائغ تسعيرهما، ولم أجهّز عرضاً لقطعة واحدة.",
        "multi_order_handover": "سجلت طلبك لعدد {count} من الخواتم بهذا التصميم، أحدها مقاس {size_a} والآخر مقاس {size_b}. طلبت من الصائغ تسعيرهما معاً، ولم أجهّز عرضاً لخاتم واحد.",
        "stone_type_photo": "لا مشكلة، يمكن استخدام الصورة كمرجع للتصميم، لكن لا أستطيع تحديد نوع الحجر منها بثقة. أخبرني بتفضيلك إن كان لديك واحد، وإلا يمكن للصائغ تحديده قبل التسعير.",
        "stone_type_handover": "لا أستطيع تحديد نوع الحجر من الصورة وحدها بأمان، لذلك طلبت من الصائغ مراجعتها قبل التسعير. لن أخمّن نوع الحجر.",
        "pick_change_what": "نعم، يمكنني تخصيص هذه القطعة. ما الذي ترغب في تغييره، مثل الأحجار أو عددها أو موضعها أو التصميم؟",
        "pick_customization_count_clarify": "نعم، يمكنني تخصيص {piece}. ذكرت {count} من أحجار الياقوت الصغيرة على الجانبين. هل تقصد {count} إجمالاً أم {count} على كل جانب؟",
        "custom_design_handover": "سجلت التعديلات التي طلبتها على {piece} وطلبت من الصائغ مراجعة التصميم وإعداد تقدير للسعر. لن أرسل القطعة الأصلية من المخزون للموافقة كما هي.",
        "help_pick_again": "هذه أقرب القطع المتوفرة لدينا. اضغط على قطعة لاختيارها، أو أخبرني أيها تقصد، أو اختر لا شيء منها لأجهّز لك عرضاً مخصصاً.",
        "advice_karat": ("لا مشكلة. عيار {karat_a} هو الخيار الكلاسيكي للمجوهرات الذهبية، وعيار {karat_b} هو المعتاد للقطع المرصعة لأنه أكثر متانة. "
                         "أيهما تفضل؟ ويمكنك أيضاً الضغط على التحدث مع الصائغ."),
        "advice_colour": "لا مشكلة. الذهب الأصفر هو الخيار التقليدي، والوردي دافئ وعصري، والأبيض يناسب الألماس. أيها تفضل؟",
        "handover_wait": "تم التسجيل. الصائغ لديه طلبك وسيتواصل معك قريباً.",
        "help_handover": "لم أستطع الحصول على كل ما يلزم للتسعير، لذلك طلبت من الصائغ التواصل معك.",
        "help_human": "بالتأكيد. طلبت من الصائغ التواصل معك.",
        "help_stuck": "أواجه صعوبة في الفهم. طلبت من الصائغ التواصل معك.",
        "ask_karat": "لمتابعة تصميمك، ما عيار الذهب الذي تفضّله: {karat_options}؟",
        "ask_karat_after_rates": "بعد أن تتاح لك فرصة مراجعة الأسعار، أي عيار تفضّل لقطعتك؟",
        "ask_karat_clarify": "ذكرت {karat_options}. هل تريد أحدهما لهذه القطعة أم أنهما لقطعتين منفصلتين؟",
        "photo_seen_both": "شكراً على الصورة. أرى معدناً {metal} وحوالي {count} أحجار صغيرة. سأعتمدها مرجعاً وسيراجع الصائغ التفاصيل.",
        "photo_seen_metal": "شكراً على الصورة. أرى معدناً {metal}. سأعتمدها مرجعاً وسيراجع الصائغ التفاصيل.",
        "photo_seen_stones": "شكراً على الصورة. أرى حوالي {count} أحجار صغيرة. سأعتمدها مرجعاً وسيراجع الصائغ التفاصيل.",
        "readback": "قبل أن أجهّز عرض السعر، أتأكد أنني فهمت طلبك: {summary}. هل كل شيء صحيح، أم تريد تغيير شيء؟",
        "readback_budget": ("قبل أن أجهّز عرض السعر، أتأكد أنني فهمت طلبك: {summary}، وميزانيتك {budget} درهم{budget_scope}. "
                                   "هل كل شيء صحيح، وهل الميزانية ثابتة أم يوجد مجال؟"),
        "readback_b": "للتأكد قبل أن أجهّز عرض السعر: {summary}. هل كل شيء صحيح، أم تريد تغيير شيء؟",
        "readback_c": "هذا ما لدي حتى الآن: {summary}. هل هو صحيح، أم تريد تغيير شيء؟",
        "readback_budget_b": "للتأكد قبل أن أجهّز عرض السعر: {summary}، وميزانيتك {budget} درهم{budget_scope}. هل كل شيء صحيح، وهل الميزانية ثابتة أم يوجد مجال؟",
        "readback_budget_c": "هذا ما لدي حتى الآن: {summary}، وميزانيتك {budget} درهم{budget_scope}. هل هو صحيح، وهل الميزانية ثابتة أم مرنة؟",
        "readback_change": "بالتأكيد. ماذا تريد أن تغيّر؟",
        "ask_stone_carat_clarify": "يمكننا صنع {stone} بأي من الحجمين. ذكرت {carat_options} قيراط: أيهما تريد؟",
        "ask_colour": "ما لون الذهب الذي تريده: أصفر أو أبيض أو وردي؟",
        "ask_size_ring": "ما مقاس الخاتم؟ إن لم تكن متأكداً فاضغط \"ساعدني في معرفة مقاسي\".",
        "ask_size_bangle": "ما مقاس الإسورة بالإنش؟ إن لم تكن متأكداً فاضغط \"ساعدني في معرفة مقاسي\".",
        "ask_size_length": "ما الطول الذي تريده بالسنتيمتر؟",
        "ask_size_clarify": "ذكرت أكثر من مقاس ({size_options}). أيهما تريد؟",
        "ask_stone_type": "ما نوع الحجر الرئيسي: ألماس أو ياقوت أو سفير أو زمرد أو غير ذلك؟",
        "ask_stone_type_choice": "ذكرت {stone_a} و{stone_b}. أيهما تفضل كحجر رئيسي؟ ويمكنك أيضاً إخباري إن كنت تريدهما معاً.",
        "ask_stone_type_both_clarify": "فهمت أنك ذكرت {stone_a} و{stone_b}. هل تريدهما معاً في الخاتم أم أحدهما فقط كحجر رئيسي؟",
        "multiple_stone_options_handover": "سجلت أنك تفكر في كل من {stone_a} و{stone_b}. طلبت من الصائغ تأكيد موضعهما وحجميهما قبل إعداد أي عرض.",
        "stone_price_comparison_handover": "يعتمد فرق السعر على حجم الحجر وجودته وطريقة تركيبه، لذلك لا أستطيع إعطاء رقم موثوق الآن. سجلت ميزانيتك البالغة {budget} درهم وطلبت من الصائغ مقارنة خيارات {stone_a} و{stone_b} ضمنها قبل إعداد أي عرض.",
        "ask_stone_carat": "ما الحجم الذي تريده بالقيراط بالنسبة إلى {stone}؟ الأحجام الشائعة هي {carat_options}.",
        "ask_stone_carat_fit": ("للبقاء ضمن ميزانيتك البالغة نحو {budget} درهم، يناسبك {stone} بحجم {suggested_carat} قيراط تقريباً، "
                                "بسعر تقديري من {suggested_low} إلى {suggested_high} درهم. هل يناسبك هذا الحجم أم تفضّل حجماً آخر؟"),
        "ask_stone_carat_fit_unsure": ("مفهوم، سأساعدك في الاختيار بدلاً من التخمين. للبقاء ضمن ميزانيتك البالغة {budget} درهم، "
                                      "يقترح تقديرنا الحالي حجماً يقارب {suggested_carat} قيراط من {stone}، بتكلفة تقديرية من "
                                      "{suggested_low} إلى {suggested_high} درهم. هل تريدني أن أعتمده كبداية أم أطلب من الصائغ "
                                      "اقتراح الحجم؟"),
        "ask_budget": "هل لديك ميزانية محددة؟",
        "ask_stock_choice": ("لدينا بعض القطع المشابهة في المخزون، ويمكننا أيضاً تصنيع القطعة حسب مواصفاتك بالضبط. "
                             "هل تود الاطلاع على خيارات المخزون، أم عرض سعر مخصص، أم الاثنين معاً؟"),
        "stock_choice_size_noted": "شكراً، سجلت مقاس خاتمك.",
        "stock_choice_weight_noted": "شكراً، سجلت الوزن التقريبي المطلوب وهو {weight} غرام.",
        "uk_ring_size_clarify": "لا أستطيع تحويل مقاسات الخواتم البريطانية بالحروف بدقة. هل يمكنك ذكر المقاس المكافئ بالنظام الأمريكي أو الأوروبي؟",
        "stone_carat_range_noted": "سجلت الحجم التقريبي للحجر الرئيسي من {carat_low} إلى {carat_high} قيراط.",
        "stock_note_karat": ("ملاحظة: لا توجد بين هذه القطع قطعة بعيار {karat_value}. أقرب ما لدينا هو ذهب {stock_karats}. "
                             "يمكننا صنع قطعة مخصصة بعيار {karat_value}."),
        "stock_note_colour": ("ملاحظة: لا توجد بين هذه القطع قطعة بذهب {colour}. أقرب ما لدينا هو ذهب {stock_colours}. "
                              "يمكننا صنع قطعة مخصصة بذهب {colour}."),
        "stock_note_carat": ("ملاحظة: لا توجد بين هذه القطع قطعة بحجر {stone} بوزن {carat_value} قيراط. أقرب ما لدينا حوالي {stock_carats} قيراط. "
                             "يمكننا صنع قطعة مخصصة بحجر {stone} بوزن {carat_value} قيراط."),
        "stock_note_combination": ("ملاحظة: لا توجد بين هذه القطع قطعة بعيار {karat_value} وبذهب {colour} كما طلبت. هذه أقرب "
                                   "القطع المتوفرة، ويمكننا أيضاً صنع قطعة مخصصة حسب اختيارك تماماً."),
        "stock_note_both": ("ملاحظة: لا توجد بين هذه القطع قطعة بعيار {karat_value} وبذهب {colour} كما طلبت. أقرب ما لدينا هو "
                            "{stock_karats} بذهب {stock_colours}. يمكننا صنع قطعة مخصصة تماماً حسب مواصفاتك."),
        "order_confirmed": "شكراً لك، تم تأكيد طلبك. رقمك المرجعي {ref}. سيبدأ الورشة العمل على قطعتك وسنوافيك بالمستجدات هنا.",
        "order_ready": "أخبار سارة: قطعتك جاهزة. رقمك المرجعي {ref}. سنتواصل معك بشأن الاستلام أو التوصيل.",
        "order_delivered": "تم تسليم قطعتك. شكراً لاختيارك لنا. كان رقمك المرجعي {ref}.",
        "stock_options_intro": "هذه أقرب القطع المتوفرة لدينا في المخزون والمطابقة لطلبك، ولكل قطعة سعرها النهائي. أي قطعة تفضل؟",
        "stock_options_more_intro": "هذه أقرب القطع المطابقة المتوفرة لدينا، ولكل قطعة سعرها النهائي. لدي خيارات أخرى مطابقة إن رغبت في استعراضها؛ اختر قطعة أو اطلب عرض المزيد.",
        "stock_browse_intro": "إليك بعض القطع المتوفرة في مجموعتنا بألوان الذهب المتاحة، ولكل قطعة سعرها النهائي. أي تصميم يعجبك؟ إذا كان لديك لون مفضل، أخبرني لأضيّق الخيارات.",
        "stock_browse_more_intro": "إليك بعض القطع من مجموعتنا، ولكل قطعة سعرها النهائي، ولدينا المزيد. أي تصميم يعجبك؟ إذا كان لديك لون مفضل، أخبرني لأضيّق الخيارات.",
        "no_more_stock_options": "هذه كل القطع المطابقة التي وجدتها في المخزون لهذا البحث. يمكنني تضييق الخيارات حسب التصميم أو لون الذهب، أو مساعدتك في تصميم مخصص. هل ترغب في اختيار واحدة أم تغيير ما تبحث عنه؟",
        "bundle_intro": ("اعتمد الصائغ الخيارين لك: قطعة مصنوعة حسب مواصفاتك بالضبط، وقطعة من مخزوننا. "
                         "يرجى قبول الخيار الذي تفضله."),
        "bundle_rejected": "لم يتمكن الصائغ من اعتماد أي من الخيارين. هل ترغب في تعديل التصميم أو طلب تقدير جديد؟",
        "bundle_intro_karats": ("اعتمد الصائغ الخيارين لك: القطعة نفسها بعيارين مختلفين. "
                                "يرجى قبول الخيار الذي تفضله."),
        "bundle_acceptance_recorded": "فهمت. سجلت اختيارك لخيار {option}.",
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
        "followup_proceed": "حسناً، أبلغت الصائغ بقرارك. سيراجع الطلب قبل إرسال أي عرض سعر.",
        "followup_declined": "حسناً، أغلقت هذا الطلب. لن يتم إرسال عرض سعر.",
        "followup_clarify": "للتأكد من فهمي، هل تريد متابعة الطلب الحالي، أو تغيير شيء، أو التوقف؟",
        "followup_question_handover": "سجلت سؤالك وأبلغت الصائغ به. هل تريد متابعة الطلب الحالي، أو تغيير شيء، أو التوقف؟",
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
