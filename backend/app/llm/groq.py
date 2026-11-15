"""Groq (OpenAI-compatible chat completions) adapter. Ported from SpecVision AI, with image input."""
from __future__ import annotations

import base64

import httpx

from app.config import Settings

from .base import LLMProvider, LLMProviderError


class GroqProvider(LLMProvider):
    name = "groq"

    def __init__(self, settings: Settings):
        self.s = settings

    def _post(self, payload: dict) -> str:
        if not self.s.groq_api_key:
            raise LLMProviderError("Groq API key is not configured.")
        headers = {"Authorization": f"Bearer {self.s.groq_api_key}"}
        try:
            with httpx.Client(timeout=self.s.llm_request_timeout_seconds) as c:
                resp = c.post(f"{self.s.groq_base_url}/chat/completions", json=payload, headers=headers)
        except httpx.TimeoutException as e:
            raise LLMProviderError(f"Groq request timed out after {self.s.llm_request_timeout_seconds}s") from e
        except httpx.HTTPError as e:
            raise LLMProviderError(f"Groq request failed: {e.__class__.__name__}") from e
        if resp.status_code >= 400:
            raise LLMProviderError(f"Groq returned HTTP {resp.status_code}")
        try:
            return resp.json()["choices"][0]["message"]["content"]
        except (KeyError, IndexError, ValueError) as e:
            raise LLMProviderError("Groq response had an unexpected shape") from e

    def generate_json(self, system, user, *, model=None, image=None, image_mime="image/jpeg"):
        if image is not None:
            b64 = base64.b64encode(image).decode("ascii")
            content = [{"type": "text", "text": user},
                       {"type": "image_url", "image_url": {"url": f"data:{image_mime};base64,{b64}"}}]
            model = model or self.s.llm_vision_model
        else:
            content, model = user, model or self.s.llm_primary_model
        return self._post({"model": model, "temperature": 0, "response_format": {"type": "json_object"},
                           "messages": [{"role": "system", "content": system},
                                        {"role": "user", "content": content}]})

    def generate_text(self, system, user, *, model=None):
        return self._post({"model": model or self.s.llm_primary_model, "temperature": 0.3,
                           "messages": [{"role": "system", "content": system},
                                        {"role": "user", "content": user}]})
