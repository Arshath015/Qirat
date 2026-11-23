"""Public size finder used by the chat (no customer data involved):

    GET /api/sizing/ring?diameter_mm=17.3            (or circumference_mm=54.4)
    GET /api/sizing/bangle?diameter_mm=62            (or hand_circumference_mm=200)
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from app.spec import sizing

router = APIRouter()


@router.get("/sizing/ring")
def ring(diameter_mm: float | None = None, circumference_mm: float | None = None):
    if (diameter_mm is None) == (circumference_mm is None):
        raise HTTPException(422, "Give either diameter_mm or circumference_mm.")
    try:
        return (sizing.ring_from_diameter(diameter_mm) if diameter_mm is not None
                else sizing.ring_from_circumference(circumference_mm))
    except sizing.SizeError as e:
        raise HTTPException(422, str(e))


@router.get("/sizing/bangle")
def bangle(diameter_mm: float | None = None, hand_circumference_mm: float | None = None):
    if (diameter_mm is None) == (hand_circumference_mm is None):
        raise HTTPException(422, "Give either diameter_mm or hand_circumference_mm.")
    try:
        return (sizing.bangle_from_diameter(diameter_mm) if diameter_mm is not None
                else sizing.bangle_from_hand(hand_circumference_mm))
    except sizing.SizeError as e:
        raise HTTPException(422, str(e))
