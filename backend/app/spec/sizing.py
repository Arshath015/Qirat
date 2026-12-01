"""Finding a ring or bangle size without a visit to the shop.

Most people do not know their ring size, and a chat cannot slide a ring onto a finger. These conversions turn what a customer CAN
measure at home into a size:

  ring    inside diameter of a ring they already own (mm)            -> size
          length of a paper or string strip wrapped round the finger -> size   (circumference, mm)
  bangle  inside diameter of a bangle they own (mm)                  -> standard size in inches
          the hand's circumference at the knuckles, thumb tucked (mm) -> the smallest standard size that still slips over it

Ring sizes are reported on the US scale (the numbers used in the UAE, stored as kind ``ring_size_ae``), with the EU (ISO)
circumference in millimetres alongside (UK letters are left out: published charts disagree). Pure maths, no I/O, so the chat sheet, the API and the free-text reader all agree.
"""
from __future__ import annotations

import math
import re
from decimal import Decimal

RING_DIAMETER_MM = (12.0, 24.0)  # a human finger: below or above this is a typo or the wrong object
BANGLE_DIAMETER_MM = (45.0, 90.0)
BANGLE_STANDARD_IN = (2.0, 2.2, 2.4, 2.6, 2.8, 3.0)  # the sizes bangles are made in, inches of inside diameter
MM_PER_INCH = 25.4
US_ZERO_MM = 11.63  # inside diameter of US size 0
US_STEP_MM = 0.8128  # each full US size


class SizeError(ValueError):
    pass


def _half(x: float) -> float:
    return round(x * 2) / 2


def ring_from_diameter(diameter_mm: float) -> dict:
    lo, hi = RING_DIAMETER_MM
    if not (lo <= diameter_mm <= hi):
        raise SizeError(f"A ring's inside diameter is between {lo:g} and {hi:g} mm; {diameter_mm:g} mm does not look right.")
    circumference = math.pi * diameter_mm
    us = _half((diameter_mm - US_ZERO_MM) / US_STEP_MM)
    return {"kind": "ring", "us": _num(us), "eu": _num(round(circumference * 2) / 2),
            "diameter_mm": round(diameter_mm, 1), "circumference_mm": round(circumference, 1)}


def ring_from_circumference(circumference_mm: float) -> dict:
    return ring_from_diameter(circumference_mm / math.pi)


def bangle_from_diameter(diameter_mm: float, *, round_up: bool = False) -> dict:
    lo, hi = BANGLE_DIAMETER_MM
    if not (lo <= diameter_mm <= hi):
        raise SizeError(f"A bangle's inside diameter is between {lo:g} and {hi:g} mm; {diameter_mm:g} mm does not look right.")
    inches = diameter_mm / MM_PER_INCH
    if round_up:  # a hand has to pass through the bangle: never pick one that is too small
        fits = [s for s in BANGLE_STANDARD_IN if s >= inches - 0.02]
        size = fits[0] if fits else BANGLE_STANDARD_IN[-1]
    else:
        size = min(BANGLE_STANDARD_IN, key=lambda s: abs(s - inches))
    return {"kind": "bangle", "size_in": f"{size:.1f}", "diameter_mm": round(diameter_mm, 1),
            "size_mm": round(size * MM_PER_INCH, 1)}


def bangle_from_hand(hand_circumference_mm: float) -> dict:
    return bangle_from_diameter(hand_circumference_mm / math.pi, round_up=True)


def _num(x: float) -> str:
    return f"{x:g}"


# ---- reading a size the customer typed ("my finger is 54 mm round", "inside diameter 17.3mm", "bangle 2.6")
def ring_number_from_mm(mm: Decimal) -> Decimal | None:
    """A millimetre figure for a ring: 12-24 is the inside diameter, 38-76 the circumference. Anything else is not a ring."""
    n = float(mm)
    try:
        if 12 <= n <= 24:
            return Decimal(ring_from_diameter(n)["us"])
        if 38 <= n <= 76:
            return Decimal(ring_from_circumference(n)["us"])
    except SizeError:
        return None
    return None


def equivalent_us_eu_ring_size(text: str) -> Decimal | None:
    """Return the US size when the current message's labelled US and EU sizes agree."""
    us_match = re.search(r"\bUS(?:\s*(?:ring\s+)?size)?\s*#?\s*(\d{1,2}(?:\.\d+)?)\b", text, re.I)
    eu_match = re.search(r"\bEU(?:\s*(?:ring\s+)?size)?\s*#?\s*(\d{2}(?:\.\d+)?)\b", text, re.I)
    if not us_match or not eu_match:
        return None
    us_size, eu_size = Decimal(us_match.group(1)), Decimal(eu_match.group(1))
    converted_eu_size = ring_number_from_mm(eu_size)
    return us_size if converted_eu_size == us_size else None


def bangle_inches_from_mm(mm: Decimal) -> Decimal | None:
    """45-90 mm is the inside diameter; 140-280 mm is the hand's circumference."""
    n = float(mm)
    try:
        if 45 <= n <= 90:
            return Decimal(bangle_from_diameter(n)["size_in"])
        if 140 <= n <= 280:
            return Decimal(bangle_from_hand(n)["size_in"])
    except SizeError:
        return None
    return None
