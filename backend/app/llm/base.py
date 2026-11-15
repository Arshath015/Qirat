"""One provider interface for every LLM call in the system, so the endpoint is swappable
(e.g. to a UAE-hosted model). Ported from SpecVision AI's LLMProvider, extended with text
generation and optional image input.

The LLM plans and talks. It never produces a number that reaches a customer: see
app.planner and app.numcheck."""
from __future__ import annotations

from abc import ABC, abstractmethod


class LLMProviderError(Exception):
    """Network failure, timeout or non-2xx response. Never contains keys or headers."""


class LLMProvider(ABC):
    name: str = "unknown"

    @abstractmethod
    def generate_json(self, system: str, user: str, *, model: str | None = None,
                      image: bytes | None = None, image_mime: str = "image/jpeg",
                      temperature: float | None = None) -> str:
        """Return the raw JSON text of the response (callers parse and validate)."""

    @abstractmethod
    def generate_text(self, system: str, user: str, *, model: str | None = None) -> str:
        """Return free text (used for tone only; templates carry the numbers)."""
