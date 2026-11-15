"""Number formatting for templates. Arabic output uses Arabic-Indic digits; the number check
reads both scripts, so a rendered message round-trips back to the same Decimals."""
from __future__ import annotations

from decimal import Decimal

_TO_ARABIC = str.maketrans("0123456789,.", "٠١٢٣٤٥٦٧٨٩٬٫")


def format_amount(value: Decimal, lang: str = "en", places: int = 2) -> str:
    text = f"{value:,.{places}f}"
    return text.translate(_TO_ARABIC) if lang == "ar" else text


def format_number(value: Decimal | int, lang: str = "en") -> str:
    text = f"{value:,}" if isinstance(value, int) else f"{value.normalize():f}"
    return text.translate(_TO_ARABIC) if lang == "ar" else text
