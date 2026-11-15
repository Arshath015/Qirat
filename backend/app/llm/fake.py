"""Deterministic provider for tests and offline demos. Scripted replies, or a callable."""
from __future__ import annotations

from typing import Callable

from .base import LLMProvider, LLMProviderError


class FakeLLM(LLMProvider):
    name = "fake"

    def __init__(self, json_replies: list[str] | Callable[[str, str], str] | None = None,
                 text_reply: str = ""):
        self.json_replies = json_replies
        self.text_reply = text_reply
        self.calls: list[dict] = []

    def generate_json(self, system, user, *, model=None, image=None, image_mime="image/jpeg", temperature=None):
        self.calls.append({"kind": "json", "system": system, "user": user, "image": image is not None})
        if callable(self.json_replies):
            return self.json_replies(system, user)
        if not self.json_replies:
            raise LLMProviderError("FakeLLM has no scripted JSON reply.")
        return self.json_replies.pop(0)

    def generate_text(self, system, user, *, model=None):
        self.calls.append({"kind": "text", "system": system, "user": user})
        return self.text_reply
