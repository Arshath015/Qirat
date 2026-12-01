"""Groq (OpenAI-compatible chat completions) adapter with a failover key pool.

A rate limit belongs to one key AND one model (Groq counts each model's quota apart), so it parks only that pair.
Keys come from GROQ_API_KEY_1, _2, ... (the same naming as the Catalog Agent) and are tried in FIXED priority order, not
round-robin. Each key remembers its own state: a 429 puts that key on cooldown for the time Groq says ("try again in
26m50s"), so a known-exhausted key is skipped with no network call (a rejected request still counts against quota);
an auth failure parks a key for an hour; network errors and 5xx for a minute. No key value is ever logged, returned or
put in an exception message: only its 1-based index.

Models (checked against GET /v1/models for this account): openai/gpt-oss-120b for language, openai/gpt-oss-20b as the
fallback, qwen/qwen3.8-27b for photos (the Llama vision model is no longer offered).
"""
from __future__ import annotations

import base64
import re
import time
from dataclasses import dataclass, field
from typing import Callable

import httpx

from app.config import Settings

from .base import LLMProvider, LLMProviderError

COOLDOWN_NETWORK = 10.0  # a blip is not a dead key: retry soon
MAX_TRANSIENT_FAILURES = 3  # per request, so one outage cannot park every key
COOLDOWN_RATE_LIMIT_UNKNOWN = 300.0
COOLDOWN_AUTH = 3600.0


@dataclass
class KeySlot:
    index: int  # 1-based, for logs and errors only
    key: str
    until: float = 0.0  # monotonic time before which this key is skipped (rejected, or the network failed)
    model_until: dict = field(default_factory=dict)  # model -> time before which this key is rate limited for it


def parse_retry_after(text: str) -> float | None:
    """Groq's '...try again in 26m50.496s' (or '50.4s') hint, in seconds."""
    m = re.search(r"try again in\s+(?:(\d+)m)?(\d+(?:\.\d+)?)s", text, re.I)
    if not m:
        return None
    return (int(m.group(1)) * 60 if m.group(1) else 0) + float(m.group(2))


class KeyPool:
    def __init__(self, keys: list[str], clock: Callable[[], float] = time.monotonic):
        self.slots = [KeySlot(i, k) for i, k in enumerate(keys, 1)]
        self.clock = clock

    def available(self, model: str | None = None) -> list[KeySlot]:
        now = self.clock()
        return [s for s in self.slots if s.until <= now and s.model_until.get(model, 0.0) <= now]

    def park(self, slot: KeySlot, seconds: float, model: str | None = None) -> None:
        if model is None:
            slot.until = self.clock() + seconds
        else:
            slot.model_until[model] = self.clock() + seconds

    def status(self) -> list[dict]:
        now = self.clock()
        return [{"key": s.index, "available": s.until <= now, "retry_in_s": max(0, round(s.until - now))}
                for s in self.slots]


class GroqProvider(LLMProvider):
    name = "groq"

    def __init__(self, settings: Settings, pool: KeyPool | None = None, client: httpx.Client | None = None):
        self.s = settings
        self.pool = pool or KeyPool(settings.groq_keys)
        self._client = client

    # ------------------------------------------------------------------ transport
    def _post(self, payload: dict) -> str:
        if not self.pool.slots:
            raise LLMProviderError("No Groq API key is configured.")
        tried = 0
        transient = 0
        last = ""
        for slot in self.pool.available(payload.get("model")):
            tried += 1
            try:
                if self._client is not None:
                    resp = self._client.post(f"{self.s.groq_base_url}/chat/completions", json=payload,
                                             headers={"Authorization": f"Bearer {slot.key}"})
                else:
                    with httpx.Client(timeout=self.s.llm_request_timeout_seconds) as c:
                        resp = c.post(f"{self.s.groq_base_url}/chat/completions", json=payload,
                                      headers={"Authorization": f"Bearer {slot.key}"})
            except httpx.HTTPError as e:
                self.pool.park(slot, COOLDOWN_NETWORK)
                last = f"key {slot.index}: {e.__class__.__name__}"
                transient += 1
                if transient >= MAX_TRANSIENT_FAILURES:
                    break
                continue
            if resp.status_code == 429:
                wait = parse_retry_after(resp.text) or COOLDOWN_RATE_LIMIT_UNKNOWN
                self.pool.park(slot, wait + 1, payload.get("model"))
                last = f"key {slot.index}: rate limited"
                continue
            if resp.status_code in (401, 403):
                self.pool.park(slot, COOLDOWN_AUTH)
                last = f"key {slot.index}: rejected (HTTP {resp.status_code})"
                continue
            if resp.status_code >= 500:
                self.pool.park(slot, COOLDOWN_NETWORK)
                last = f"key {slot.index}: HTTP {resp.status_code}"
                transient += 1
                if transient >= MAX_TRANSIENT_FAILURES:
                    break
                continue
            if resp.status_code >= 400:  # a bad request or unknown model is not the key's fault: do not rotate
                raise LLMProviderError(f"Groq returned HTTP {resp.status_code} for model {payload.get('model')}")
            try:
                content = resp.json()["choices"][0]["message"]["content"]
            except (KeyError, IndexError, ValueError) as e:
                raise LLMProviderError("Groq response had an unexpected shape") from e
            if not content:
                raise LLMProviderError("Groq returned an empty message")
            return content
        raise LLMProviderError(f"No Groq key could serve the request ({last or 'all keys cooling down'}; {tried} tried)")

    def _base(self, model: str, system: str, user, *, json_mode: bool, temperature: float) -> dict:
        p: dict = {"model": model, "temperature": temperature,
                   "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        if model.startswith("openai/gpt-oss"):
            # a reasoning model: keep thinking short and leave room for the answer
            p.update({"reasoning_effort": "low", "include_reasoning": False, "max_completion_tokens": 2000})
        else:
            p["max_completion_tokens"] = 1200
        if json_mode:
            p["response_format"] = {"type": "json_object"}
        return p

    # ------------------------------------------------------------------ interface
    def generate_json(self, system, user, *, model=None, image=None, image_mime="image/jpeg", temperature=None):
        if image is not None:
            b64 = base64.b64encode(image).decode("ascii")
            content = [{"type": "text", "text": user},
                       {"type": "image_url", "image_url": {"url": f"data:{image_mime};base64,{b64}"}}]
            # the vision model is not run in JSON mode; callers strip code fences and validate
            return self._post(self._base(model or self.s.llm_vision_model, system, content, json_mode=False,
                                         temperature=0))
        return self._post(self._base(model or self.s.llm_primary_model, system, user, json_mode=True,
                                     temperature=0 if temperature is None else temperature))

    def generate_text(self, system, user, *, model=None):
        return self._post(self._base(model or self.s.llm_primary_model, system, user, json_mode=False,
                                     temperature=0.4))
