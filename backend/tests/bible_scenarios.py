"""The scripted-conversation part of the conversation bible (version 2). Run this file to (re)write those scenarios into
test-conversations/qirat_conversation_bible.json; the scenarios S001-S147 already there are left untouched.

The scenarios are built as a MATRIX, not as a list of sentences that once failed: every kind of request is crossed with every point
in the conversation it can interrupt, with today's gold rate present and missing, in English and Arabic, with the model reachable
and not. Every turn is also judged by the invariants in bible_runner.py.
"""
from __future__ import annotations

import itertools
import json
from pathlib import Path

BIBLE = Path(__file__).resolve().parents[2] / "test-conversations" / "qirat_conversation_bible.json"

STALE = {"stale_rates": True}
DOWN = {"llm": "down"}


def say(text: str, **expect) -> dict:
    return {"say": text, **({"expect": expect} if expect else {})}


def jeweller(action: str, **expect) -> dict:
    return {"jeweller": action, **({"expect": expect} if expect else {})}


def build() -> list[dict]:
    scenarios: list[dict] = []

    def add(category: str, turns: list[dict], conditions: dict | None = None, language: str | None = None, source: str = ""):
        scenarios.append({"id": f"C{len(scenarios) + 1:03d}", "category": category, "conditions": conditions or {},
                          **({"language": language} if language else {}), **({"source": source} if source else {}),
                          "turns": turns})

    # ------------------------------------------------------------ 1. the three recordings of 1 December, word for word
    for conditions in ({}, STALE):
        priced = not conditions
        add("recorded_replay", [
            say("hii, need a ring for my engagement", spec={"piece_type": "ring"}),
            say("umm let's say 22k for now"),
            say("My ring size is US 9 (EU 60)", spec={"size": "9"}),
            say("actually before that can u just show me what designs u have", browse=True, cards=True, priced=priced,
                excludes=["Which gold colour", "couldn't find"]),
        ], conditions, source="C-2026-0057")
        add("recorded_replay", [
            say("hey"),
            say("what is the gold rate?", includes=["AED"]),
            say("my budget is like 4000 aed max, want a ring with a small diamond", spec={"budget_aed": 4000, "stone": "diamond"}),
            say("I don't know my size, I will decide later", spec={"size_deferred": True}),
            say("make it a 1 carat diamond instead", spec={"carat": "1"}, includes=["1 carat", "budget"]),
            say("18k", spec={"karat": 18}, excludes=["stone on its own already costs", "stone component is already close"]),
        ], conditions, source="C-2026-0058")
        add("recorded_replay", [
            say("Hi, I want a necklace, maybe 21k? not sure", spec={"piece_type": "necklace"}),
            say("um white is fine", spec={"colour": "white"}),
            say("yes", spec={"karat": 21}, excludes=["(?<!do )you have a budget"]),
            say("My budget is up to AED 10000", spec={"budget_aed": 10000},
                includes=["10,000"] + ([] if priced else ["update"])),
        ], conditions, source="C-2026-0059")

    # ------------------------------------------------------------ 2. browsing: every phrasing x every point it can interrupt
    phrasings = [
        "actually before that can u just show me what designs u have",
        "can i see some rings first?",
        "what have you got?",
        "do u have anything ready made",
        "lemme look at your collection",
        "send me pics of what you have pls",
        "i wanna see ur models before deciding",
        "which designs are available right now?",
        "show me all",
        "hmm not sure yet, you got any designs i can look at?",
        "could you pull up a few pieces for me to look through",
        "I'd rather pick from something you already have",
    ]
    openings = {
        "at_karat": [say("I need a gold ring for my engagement")],  # the planner chooses which detail to ask first
        "at_size": [say("I need a 22k gold ring for my engagement")],
        "at_colour": [say("I need a 22k gold ring, size 7")],
        "at_stone_size": [say("I want an 18k white gold ring with a diamond, size 7")],
        "after_rates": [say("I need a gold ring"), say("what's the price difference for all karats?")],
        "first_message": [],
    }
    cycle = itertools.cycle(phrasings)
    for conditions in ({}, STALE, DOWN):
        for _name, opening in openings.items():
            for _ in range(4):
                phrase = next(cycle)
                add("browse_matrix", [*opening, say(phrase, browse=True, cards=True, priced=not conditions.get("stale_rates"))],
                    conditions)
    ar_phrases = ["ورني التصاميم اللي عندكم", "ممكن اشوف الموديلات قبل؟", "ايش عندكم خواتم؟", "أحب أن أرى المجموعة",
                  "شو في عندكم", "اعرض القطع المتوفرة"]
    for conditions in ({}, STALE):
        for phrase in ar_phrases:
            add("browse_arabic", [say("أريد خاتم ذهب"), say(phrase, browse=True, cards=True, priced=not conditions)],
                conditions, language="ar")

    # ------------------------------------------------------------ 3. browsing that must stay honest
    for conditions in ({}, STALE):
        add("browse_honest", [say("I want a gold bracelet"),
                              say("show me what bracelets you have", browse=True, cards=False,
                                  includes=["don't have any ready-made bracelet"])],
            {**conditions, "remove_stock": "bracelet"})
    add("browse_honest", [say("I want an 18k diamond ring under AED 500"),
                          say("show me what you have", browse=True, cards=False, includes=["within your budget"])])
    add("browse_honest", [
        say("custom 18K white gold ring, size US 7, with a round 0.5 carat diamond, nothing else"),
        say("just show me what you have too", browse=True, cards=True),
    ])
    # while a quote is waiting for the jeweller, and after it was sent: still shown, order unchanged
    full = "I want a custom-made 22K white gold ring, size US 7, no stones"
    add("browse_with_quote", [say(full), say("white gold plain please"), say("5000 aed"),
                              say("can you show me your designs meanwhile?", browse=True, cards=True)])

    # ------------------------------------------------------------ 4. pieces browsed without a rate, then the rate arrives
    add("rate_missing_flow", [
        say("hi, show me your rings", browse=True, cards=True, priced=False),
        {"chip": "Rose gold solitaire", "expect": {"includes": ["jeweller will confirm"], "waiting": "jeweller"}},
        say("ok thanks"),
        jeweller("enter_rates", quote_status="pending_approval"),
        jeweller("approve", includes=["AED"]),
    ], STALE)
    add("rate_missing_flow", [
        say("I want a 21k white gold necklace, 45 cm"),
        say("My budget is up to AED 10000", includes=["update"]),
        say("any news?", includes=["pricing"]),
        jeweller("enter_rates"),
    ], STALE)

    # ------------------------------------------------------------ 5. mid-flow changes are taken in and said back
    changes = [
        ("make it a 1 carat diamond instead", {"carat": "1"}),
        ("actually make it 18k", {"karat": 18}),
        ("change the colour to rose gold", {"colour": "rose"}),
        ("my budget is actually 9000 aed", {"budget_aed": 9000}),
        ("sorry, I meant size 8", {"size": "8"}),
        ("can the stone be a ruby instead", {"stone": "ruby"}),
    ]
    base = [say("I want a ring with a 0.5 carat diamond"), say("22k"), say("size 7"), say("white gold"),
            say("budget 6000 aed")]
    for conditions in ({}, DOWN):
        for index in (1, 2, 3, 5):
            for text, expected in changes:
                needed = {"karat": 2, "colour": 4, "size": 3, "budget_aed": 5}
                field = next(iter(expected))
                if index < needed.get(field, 1):
                    continue  # a change needs something to change
                add("mid_flow_change", [*base[:index], say(text, spec=expected)], conditions)

    # ------------------------------------------------------------ 6. budget: never claimed unless given
    for opener, reply in [("I want a 21k white gold necklace", "45 cm"), ("18k yellow gold ring size 7", "no stones"),
                          ("gold bangle 22k yellow", "2.4 inches"), ("rose gold 18k pendant", "just plain")]:
        for conditions in ({}, STALE):
            add("budget_claims", [say(opener, excludes=["(?<!do )you have a budget", "your budget"]),
                                  say(reply, excludes=["(?<!do )you have a budget", "your budget"]),
                                  say("yes", excludes=["(?<!do )you have a budget"])], conditions)
    add("budget_claims", [say("ring with a 2 carat diamond, my budget is 3000 aed", includes=["budget"])])
    add("budget_claims", [say("my budget is 4000"), say("a ring with a diamond"), say("1.5 carat", includes=["budget"])])

    # ------------------------------------------------------------ 7. questions in the middle: answered, then the flow resumes
    interruptions = [
        "what is the gold rate?", "how long will it take?", "do you deliver?", "can I talk to someone about it later",
        "what did I tell you so far?", "hmm", "ok", "thanks", "why do you need that?", "is that included?",
    ]
    for conditions in ({}, STALE, DOWN):
        for text in interruptions:
            add("interruption", [say("I need a gold ring for my wedding"), say(text), say("22k", spec={"karat": 22}),
                                 say("size 7", spec={"size": "7"})], conditions)

    # ------------------------------------------------------------ 8. two values, never one chosen silently
    for text in ["maybe 18 or 22k", "18k or 21k, can't decide", "either 22 or 24"]:
        for conditions in ({}, DOWN):
            add("two_values", [say("gold ring"), say(text, includes=["18|21|22|24"], pending=["karat"])], conditions)  # asked, never chosen for them

    # ------------------------------------------------------------ 9. whole conversations, start to approved quote
    add("end_to_end", [
        say("hi, I want a ring for my engagement"),
        say("22k"),
        say("My ring size is US 9 (EU 60)"),
        say("what designs do u have", browse=True, cards=True, priced=True),
        say("none of these, a custom one please"),
        say("white gold"),
        say("no stones"),
        say("my budget is 9000 aed"),
        say("yes that's right"),
        jeweller("approve", includes=["AED"]),
    ])
    add("end_to_end", [
        say("مرحبا، أريد خاتم خطوبة"),
        say("عيار 22", spec={"karat": 22}),
        say("مقاسي 7", spec={"size": "7"}),
        say("ورني التصاميم اللي عندكم", browse=True, cards=True, priced=True),
        say("لا شيء منها، عرض مخصص"),
        say("ذهب أبيض", spec={"colour": "white"}),
        say("بدون أحجار"),
        say("ميزانيتي 9000 درهم", spec={"budget_aed": 9000}),
        say("نعم، صحيح"),
        jeweller("approve", includes=["درهم"]),
    ], language="ar")
    for conditions in (STALE, DOWN):
        add("arabic_conditions", [
            say("أريد خاتم ذهب"), say("كم سعر الذهب اليوم؟"), say("عيار 21", spec={"karat": 21}),
            say("لا أعرف مقاسي، سأحدده لاحقاً"), say("خله ألماسة 1 قيراط", spec={"carat": "1"}),
        ], conditions, language="ar")

    # ------------------------------------------------------------ 10. every earlier recording, replayed in both rate conditions
    recordings = {
        "C-2026-0030": ["i need a pair of gold diamond ring to be made for my wedding", "22 works", "one is 6 another is 7"],
        "C-2026-0031": ["i need a pair of gold diamond ring to be made for my wedding",
                        "i prefer 24, but i like to see all price and compare"],
        "C-2026-0033": ["i need a of gold ruby ring to be made for my wedding",
                        "um i dont know, can you tell todays market price for 24 and 22k?",
                        "oh, then i go with 24k, since its just 40aed difference", "My ring size is 7"],
        "C-2026-0034": ["i need a of gold ring to be made for my wedding", "um whats the price difference between 24 and 22k?"],
        "C-2026-0035": ["i need a of gold ruby ring to be made for my wedding", "what is todays market price for each?"],
        "C-2026-0036": ["i need a of gold ring to be made for my wedding", "um im not sure, whats todays price for 24 and 22?"],
        "C-2026-0037": ["i need a of gold ring to be made for my wedding", "whats todays market price for 22 and 24k?",
                        "then what about 21k?", "yes, whats the price?"],
        "C-2026-0039": ["i need a of gold ring to be made for my wedding", "um its 7", "not sure, wants the price different for all?"],
        "C-2026-0040": ["i need a of gold ring to be made for my wedding", "My ring size is 8",
                        "whats the todays market price for all?", "whats the price for 22k ?"],
        "C-2026-0043": ["im looking for a unique diamond ring, you have anything?", "My ring size is US 9 (EU 60)",
                        "im not sure, i want to see your collections", "show me all"],
        "C-2026-0044": ["i need a of gold ring to be made for my wedding", "My ring size is US 9 (EU 60)",
                        "whats the market price for 24 and 22K?", "24 is good",
                        "lets go with white gold, but i like to see some of you diamond ring collections",
                        "not sure, i like to see your collections, can you show",
                        "i like to see what you got, based on that i will pick from it"],
        "C-2026-0045": ["hey, im looking for a new gold ring with diamond in it", "i dont know, i like to explore your collections"],
        "C-2026-0046": ["hi, im looking for a gold ring with a diamond ring", "its 7",
                        "um im not sure, i like to see your collections"],
        "C-2026-0047": ["i need a of gold ring to be made for my wedding", "My ring size is US 9 (EU 60)",
                        "whats the price difference for all", "not much difference i can see, i prefer 22k",
                        "i like to see your collection first"],
        "C-2026-0050": ["i need a of gold ring to be made for my wedding", "My ring size is US 9 (EU 60)",
                        "My ring size is US 9 (EU 60)", "whats the price difference for all?",
                        "oh, then 24k is fine for me, but i like to see your ring collections"],
        "C-2026-0053": ["i need a of gold ring to be made for my wedding", "My ring size is US 9 (EU 60)",
                        "whats the market price for 24, 21 and 18?", "well im okay with 22k, but i like to see your collections"],
        "C-2026-0054": ["i need a of gold ring to be made for my wedding", "My ring size is US 9 (EU 60)",
                        "i prefer 22k, whats the price for it?", "no, whats the price for 22k?"],
        "C-2026-0055": ["i need a of gold ring to be made for my wedding", "My ring size is US 9 (EU 60)",
                        "i prefer 22k, whats the price for it?", "oh, then whats the price for other karats?",
                        "oh, there no much difference, then im good with 24k", "i like to see the collections",
                        "yeah, i like to see your all collections"],
    }
    for conditions in ({}, STALE):
        for source, texts in recordings.items():
            add("recorded_replay", [say(t) for t in texts], conditions, source=source)

    # ------------------------------------------------------------ 11. nothing is recorded that was not said; read-back corrections
    full = "I want a 22K gold ring, size US 7, with a round 1 carat diamond."
    for conditions in ({}, DOWN):
        add("nothing_invented", [say(full, spec={"colour": None}, excludes=["yellow gold ring"])], conditions)
        add("nothing_invented", [say("hii, need a ring for my engagement"), say("I don't know my size, I will decide later"),
                                 say("22K", spec={"karat": 22, "colour": None}, excludes=["yellow gold"])], conditions)
        add("readback_correction", [
            say(full), say("custom quote please"), say("white gold, and I want a ruby please",
                                                       spec={"colour": "white", "stone": "ruby"}),
        ], conditions)

    # ------------------------------------------------------------ 12. long and undecided conversations still reach a person
    add("long_conversation", [
        say("hi, I want a ring for my engagement"), say("what is the gold rate?"), say("how long will it take?"), say("22k"),
        say("what is the rate for 18k?"), say("what designs do u have", browse=True, cards=True), say("show me more options"),
        say("none of these, a custom one please"), say("size 7"), say("white gold"), say("show me your collection again", browse=True),
        say("none of these, a custom one please"), say("no stones"), say("my budget is 9000 aed"), say("what did I tell you so far?"),
        say("yes that's right"), jeweller("approve", includes=["AED"]),
    ])
    for conditions in ({}, DOWN):
        add("undecided_at_pieces", [
            say("show me your rings", browse=True, cards=True), say("not sure", cards=False),
            say("i still don't know", cards=False, waiting="jeweller"),
        ], conditions)

    # ------------------------------------------------------------ 13. found only with the live model
    add("pick_by_name", [
        say("show me your rings", browse=True, cards=True),
        {"chip": "show more", "expect": {"cards": True}},
        {"chip": "diamond", "expect": {"excludes": ["Updated:", "side stones"], "pending": ["pick_confirm"], "includes": ["(?:24|22|21|18|14|9)K (?:yellow|white|rose) gold"]}},
    ])
    add("browse_after_custom", [
        say("أريد خاتماً من الذهب عيار 22، مقاس 7، مع ألماس دائري عيار 1 قيراط."), say("قطعة حسب الطلب"),
        say("أحب أن أرى المجموعة", browse=True, cards=True),
    ], language="ar")
    add("two_values", [say("gold ring"), say("show me what you have", browse=True, cards=True),
                       say("18k or 21k, can't decide", includes=["18K or 21K|18|21"], pending=["karat"])])

    # ------------------------------------------------------------ 14. after the quote: questions, changes, then accept or restart
    done, ordered = {"until_quote": True}, "order is confirmed|تم تأكيد|طلبك"
    quoted = [say("I want a custom-made 22K yellow gold ring, size US 7, with a round 1 carat diamond"), done,
              jeweller("approve", includes=["AED"], acceptable=1, can_reply=True)]

    def accept(which: str = "latest", **expect) -> dict:
        return {"accept": which, **({"expect": expect} if expect else {})}

    unchanged = {"acceptable": 1, "can_reply": True, "excludes": ["revised"]}
    for conditions in ({}, DOWN):
        add("after_quote_questions", [
            *quoted,
            say("is VAT included in that?", includes=["VAT"], **unchanged),
            say("how long will it take if I go ahead?", includes=["order|jeweller"], **unchanged),
            say("what is the gold rate today?", includes=["AED"], acceptable=1),
            say("thanks", **unchanged),
            accept(includes=["confirmed"], acceptable=0),
        ], conditions)
        add("after_quote_questions", [
            *quoted,
            say("do you deliver to abu dhabi?", **unchanged),
            say("hmm I'm thinking about it", **unchanged),
            say("yes I'll take it", includes=["Accept"], excludes=["confirmed"], acceptable=1),
            accept(includes=["confirmed"]),
        ], conditions)
        for change, expected in [("what if I change to white gold", {"colour": "white"}),
                                 ("can you make it 18k instead", {"karat": 18}),
                                 ("actually I want a ruby instead of the diamond", {"stone": "ruby"}),
                                 ("make the stone 0.5 carat", {"carat": "0.5"}),
                                 ("change the size to 8", {"size": "8"})]:
            add("after_quote_change", [
                *quoted,
                say(change, spec=expected, includes=["revised"], acceptable=1, quote_status="pending_approval", can_reply=True),
                jeweller("approve", includes=["AED"], acceptable=1),
                accept(includes=["confirmed"], acceptable=0),
            ], conditions)
        add("after_quote_change", [
            *quoted,
            say("can you make the stone smaller", includes=["1 carat", "0.5"], pending=["tweak_carat"], acceptable=1),
            {"chip": "0.5", "expect": {"spec": {"carat": "0.5"}, "includes": ["revised"], "quote_status": "pending_approval"}},
            jeweller("approve", includes=["AED"], acceptable=1),
            accept(includes=["confirmed"]),
        ], conditions)
        add("after_quote_change", [
            *quoted,
            say("this is too expensive for me", includes=["smaller|karat"], acceptable=1, quote_status="sent", can_reply=True),
            say("18k please", spec={"karat": 18}, includes=["revised"], acceptable=1),
            jeweller("approve", includes=["AED"], acceptable=1),
        ], conditions)
        # the quote in hand stays open: accept it while the revision waits, or keep it when the revision is refused
        add("after_quote_decide", [
            *quoted,
            say("what about rose gold?", spec={"colour": "rose"}, acceptable=1),
            accept("first", includes=["confirmed"], acceptable=0, quote_status="accepted"),
        ], conditions)
        add("after_quote_decide", [
            *quoted,
            say("change it to white gold", includes=["revised"], acceptable=1),
            jeweller("reject", includes=["still stands"], acceptable=1, can_reply=True),
            accept(includes=["confirmed"]),
        ], conditions)
        add("after_quote_decide", [
            *quoted,
            say("change it to white gold", includes=["revised"]),
            say("actually make that 18k as well", spec={"karat": 18, "colour": "white"}, includes=["revised"], acceptable=1),
            say("is VAT included?", includes=["VAT"], acceptable=1),
            jeweller("approve", includes=["AED"], acceptable=1),
            accept(includes=["confirmed"]),
        ], conditions)
        add("after_quote_restart", [
            *quoted,
            say("no thanks", includes=["nothing is ordered"], **unchanged),
            {"restart": True},
            say("I need a gold necklace", spec={"piece_type": "necklace", "karat": None}),
        ], conditions)
        add("after_quote_browse", [
            *quoted,
            say("can you show me some ready made rings too?", browse=True, cards=True, acceptable=1),
            accept(includes=["confirmed"]),
        ], conditions)
    ar_quoted = [say("أريد خاتم ذهب عيار 22 أصفر مقاس 7 مع ألماسة 1 قيراط"), done, jeweller("approve", includes=["درهم"], acceptable=1)]
    for conditions in ({}, DOWN):
        add("after_quote_arabic", [
            *ar_quoted,
            say("هل السعر شامل الضريبة؟", includes=["ضريبة"], acceptable=1),
            say("ممكن تغيرها إلى ذهب أبيض؟", spec={"colour": "white"}, includes=["معدل"], acceptable=1),
            jeweller("approve", includes=["درهم"], acceptable=1),
            accept(includes=["تأكيد|رقم"], acceptable=0),
        ], conditions, language="ar")
        add("after_quote_arabic", [
            *ar_quoted,
            say("ممكن الحجر أصغر؟", pending=["tweak_carat"], acceptable=1),
            say("0.5 قيراط", spec={"carat": "0.5"}, includes=["معدل"], acceptable=1),
            jeweller("approve", includes=["درهم"], acceptable=1),
        ], conditions, language="ar")

    for conditions in ({}, DOWN):
        # found in the browser: a photo after the quote goes to the jeweller, and Accept must still open the order
        add("after_quote_photo", [
            *quoted,
            {"photo": "ring", "say": "can it look more like this one?", "expect": {"acceptable": 1, "can_reply": True}},
            accept(includes=["confirmed"], acceptable=0),
        ], conditions)
        add("after_quote_photo", [
            *quoted,
            say("I want to talk to the jeweller", includes=["jeweller"], acceptable=1),
            accept(includes=["confirmed"], acceptable=0),
        ], conditions)
        add("photo_opening", [
            {"photo": "ring", "say": "I love this one, can the centre stone be smaller? Budget around AED 5,000",
             "expect": {"excludes": ["Thank you for the photo.*Thank you for the photo"]}},
            say("sapphire", spec={"stone": "sapphire"}, excludes=["Updated: sapphire"]),
        ], conditions)

    # every choice button's own words are read as that choice, in both languages (found: the Arabic "custom quote" button
    # was answered with gold rates, because its words include "price")
    for language, opening, custom in (("en", "18K rose gold ring size 7", "A custom quote"),
                                      ("ar", "أريد خاتم ذهب عيار 22 أصفر مقاس 7", "عرض سعر مخصص")):
        for conditions in ({}, DOWN):
            add("choice_buttons", [say(opening, pending=["stock_choice"]),
                                   say(custom, excludes=["per gram", "للغرام", "أسعار الذهب", "Gold rates"])],
                conditions, language=language)

    # a karat AND colour stated outright filter the pieces; a vague look, or only one of the two, ranks them (found in the
    # browser: "18k yellow gold" also showed white, rose and 22K pieces)
    for conditions in ({}, STALE, DOWN):
        add("browse_explicit_spec", [say("can you show me what rings you have in stock, 18k yellow gold, size 7", browse=True,
                                         cards=True, cards_only={"karat": 18, "colour": "yellow"})], conditions)
        add("browse_explicit_spec", [say("show me your 18k rose gold rings", browse=True, cards=True,
                                         cards_only={"karat": 18, "colour": "rose"})], conditions)
        add("browse_vague_soft", [say("can u show me what ring designs u have", browse=True, cards=True, cards_mixed=True)],
            conditions)
        add("browse_vague_soft", [say("show me your 18k rings", browse=True, cards=True, cards_mixed=True)], conditions)
        add("browse_vague_soft", [say("I want an 18k yellow gold ring"),
                                  say("show me your whole collection", browse=True, cards=True, cards_mixed=True)], conditions)
    add("browse_explicit_spec", [say("ورني خواتم ذهب أصفر عيار 18", browse=True, cards=True,
                                     cards_only={"karat": 18, "colour": "yellow"})], language="ar")

    # two karats offered: the quick replies are those karats, never Yes / No, and tapping one records it
    for conditions in ({}, DOWN):
        chips = ["Just one, 22K", "Just one, 24K", "Two separate pieces"]
        for karat in (22, 24):
            add("two_values_chips", [say("gold ring"), say("either 22 or 24", pending=["karat"], chips=chips),
                                     {"chip": f"^Just one, {karat}K$", "expect": {"spec": {"karat": karat}}}], conditions)
        add("two_values_chips", [say("gold ring"), say("either 22 or 24", pending=["karat"], chips=chips),
                                 {"chip": "^Two separate pieces$",
                                  "expect": {"includes": ["two separate pieces.*22K.*24K.*jeweller"], "acceptable": 0}}],
            conditions)

    add("two_values_chips", [say("أريد خاتم ذهب"), say("عيار 22 أو 24", pending=["karat"]),
                             {"chip": "منفصلتين", "expect": {"includes": ["قطعتين منفصلتين.*الصائغ"]}}], language="ar")

    return scenarios


def main() -> None:
    bible = json.loads(BIBLE.read_text(encoding="utf-8"))
    old = [s for s in bible["scenarios"] if "turns" not in s]
    new = build()
    bible["bible_version"] = "2.0"
    bible["scenarios"] = old + new
    bible["scenario_count"] = len(bible["scenarios"])
    bible["categories"] = sorted({s["category"] for s in bible["scenarios"]})
    bible["turn_invariants"] = [line.strip() for line in __import__("tests.bible_runner", fromlist=["x"]).__doc__.splitlines()
                                if line.startswith("    ")]
    BIBLE.write_text(json.dumps(bible, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"bible: {len(old)} original + {len(new)} scripted = {len(bible['scenarios'])} scenarios")


if __name__ == "__main__":
    main()
