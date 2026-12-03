"""Lightweight redaction for customer text before it is reused as model context."""
from __future__ import annotations

import re

REDACTED = "[removed]"
PHONE = re.compile(r"(?<![\w.])(?:\+|00)?\(?\d{1,3}\)?(?:[\s.\-]?\d){7,13}(?![\w])")


def redact_phones(text: str) -> str:
    """Replace phone-like digit runs without masking ordinary prices or sizes."""
    return PHONE.sub(lambda match: REDACTED if len(re.sub(r"\D", "", match.group(0))) >= 9 else match.group(0), text)
