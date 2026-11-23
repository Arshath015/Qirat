"""The warm opening of the first reply. It is joined to the first question, so the customer gets ONE message, not a greeting and then a
question. Plain fixed sentences (no figures, no promises); which one is used depends on the case, so two customers rarely see the same."""
from __future__ import annotations

import zlib

GREETINGS = {
    "en": {
        "text": ["Thanks for reaching out to Qirat Jewellers!", "Hello, and thank you for getting in touch!", "Welcome to Qirat Jewellers!",
                 "Great to hear from you!", "Lovely to meet you, let's design your piece together.", "Thanks for choosing us, happy to help!"],
        "photo": ["Lovely photo, thank you for sharing it!", "Thanks for the photo, I'll use it as your reference.",
                  "Nice choice! Thanks for sending the photo.", "Thank you for the photo, great reference!",
                  "Thanks for sharing this, I'll keep it as your reference."],
    },
    "ar": {
        "text": ["شكراً لتواصلك مع مجوهرات قيراط!", "أهلاً بك، ويسعدنا تواصلك معنا!", "مرحباً بك في مجوهرات قيراط!", "سعداء بتواصلك معنا!"],
        "photo": ["صورة جميلة، شكراً لمشاركتها!", "شكراً على الصورة، سأعتمدها مرجعاً لك.", "اختيار موفق! شكراً على إرسال الصورة."],
    },
}


def greeting(case_id: str, language: str, with_photo: bool) -> str:
    """One opening line, chosen from the case id so it is stable for a case and varied between cases."""
    options = GREETINGS.get(language, GREETINGS["en"])["photo" if with_photo else "text"]
    return options[zlib.crc32(case_id.encode()) % len(options)]


def strip_greeting(body: str) -> str:
    """The message without its opening greeting (tests and logs compare the question itself)."""
    for by_kind in GREETINGS.values():
        for options in by_kind.values():
            for g in options:
                if body.startswith(g + " "):
                    return body[len(g) + 1:]
    return body
