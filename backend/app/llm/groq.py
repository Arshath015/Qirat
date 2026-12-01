"""Groq (OpenAI-compatible chat completions) adapter with a rotating key pool.

Keys come from GROQ_API_KEY_1, _2, ... and are used in turn (round robin), so load is spread over all of them. Groq counts
quota per ORGANISATION and per model, not per key: several keys of one organisation share one allowance. A 429 names the
organisation, so the pool learns which keys belong together and parks all of them, for that model only, for as long as Groq
says; none is tried again (a rejected request still costs quota). An auth failure parks a key for an hour; network errors and
5xx for a few seconds. When every key is resting for the language model, the request goes to the fallback language model; when
both are, it waits up to ``llm_max_key_wait_seconds`` for the first key to come back before giving up. One pool is shared by
the whole process. No key value or organisation id is ever logged, returned or put in an exception message.

Models: openai/gpt-oss-120b for language, openai/gpt-oss-20b as the fallback, qwen/qwen3.8-27b for photos.
"""
from __future__ import annotations

import base64
import re
import threading
import time
from collections import Counter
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
    org: str | None = None  # learned from a rate-limit reply; keys of one organisation share its quota

    def ready_at(self, model: str | None) -> float:
        return max(self.until, self.model_until.get(model, 0.0))


def parse_retry_after(text: str) -> float | None:
    """Groq's '...try again in 1h2m3.5s' (or '26m50.4s', '50.4s', '780ms') hint, in seconds."""
    m = re.search(r"try again in\s+((?:\d+h)?(?:\d+m(?!s))?(?:\d+(?:\.\d+)?(?:ms|s))?)", text, re.I)
    if not m or not m.group(1):
        return None
    units = {"h": 3600.0, "m": 60.0, "s": 1.0, "ms": 0.001}
    return sum(float(v) * units[u.lower()] for v, u in re.findall(r"(\d+(?:\.\d+)?)(ms|h|m|s)", m.group(1), re.I))


class KeyPool:
    def __init__(self, keys: list[str], clock: Callable[[], float] = time.monotonic):
        self.slots = [KeySlot(i, k) for i, k in enumerate(keys, 1)]
        self.clock = clock
        self._turn = 0  # where the next search for a key starts
        self._lock = threading.Lock()

    def take(self, model: str | None = None, skip: set[int] | None = None) -> KeySlot | None:
        """The next key in the rotation that is ready for this model, or None."""
        with self._lock:
            now = self.clock()
            for step in range(len(self.slots)):
                slot = self.slots[(self._turn + step) % len(self.slots)]
                if slot.ready_at(model) <= now and not (skip and slot.index in skip):
                    self._turn = slot.index % len(self.slots)
                    return slot
            return None

    def available(self, model: str | None = None) -> list[KeySlot]:
        now = self.clock()
        return [s for s in self.slots if s.ready_at(model) <= now]

    def seconds_until_ready(self, models: list[str]) -> float | None:
        now = self.clock()
        waits = [s.ready_at(m) - now for s in self.slots for m in models]
        return max(0.0, min(waits)) if waits else None

    def park(self, slot: KeySlot, seconds: float, model: str | None = None, org: str | None = None) -> None:
        with self._lock:
            until = self.clock() + seconds
            if model is None:
                slot.until = until
                return
            slot.org = org or slot.org
            for other in self.slots:
                if other is slot or (slot.org and other.org == slot.org):
                    other.model_until[model] = max(until, other.model_until.get(model, 0.0))

    def status(self) -> list[dict]:
        now = self.clock()
        return [{"key": s.index, "available": s.until <= now,
                 "retry_in_s": max(0, round(s.until - now)),
                 "limited_models": sorted(m for m, t in s.model_until.items() if t > now)} for s in self.slots]


_SHARED: dict[tuple[str, ...], KeyPool] = {}
_SHARED_LOCK = threading.Lock()


def shared_pool(keys: list[str]) -> KeyPool:
    """One pool per set of keys for the whole process: what one request learns about a quota, every request knows."""
    with _SHARED_LOCK:
        return _SHARED.setdefault(tuple(keys), KeyPool(keys))


class GroqProvider(LLMProvider):
    name = "groq"

    def __init__(self, settings: Settings, pool: KeyPool | None = None, client: httpx.Client | None = None,
                 sleep: Callable[[float], None] = time.sleep):
        self.s = settings
        self.pool = pool if pool is not None else shared_pool(settings.groq_keys)
        self._client = client
        self._sleep = sleep
        self.stats: Counter = Counter()  # calls, failed, served:<model>, waited_s
        self.errors: list[str] = []  # the reasons of the most recent failed requests

    # ------------------------------------------------------------------ transport
    def _post(self, payload: dict) -> str:
        self.stats["calls"] += 1
        try:
            return self._request(payload)
        except LLMProviderError as e:
            self.stats["failed"] += 1
            self.errors = [*self.errors[-9:], re.sub(r"org_\w+", "org", str(e))[:200]]
            raise

    def _send(self, payload: dict, slot: KeySlot) -> httpx.Response:
        url, headers = f"{self.s.groq_base_url}/chat/completions", {"Authorization": f"Bearer {slot.key}"}
        if self._client is not None:
            return self._client.post(url, json=payload, headers=headers)
        with httpx.Client(timeout=self.s.llm_request_timeout_seconds) as c:
            return c.post(url, json=payload, headers=headers)

    def _request(self, payload: dict) -> str:
        if not self.pool.slots:
            raise LLMProviderError("No Groq API key is configured.")
        models = [payload["model"]]
        if models[0] == self.s.llm_primary_model and self.s.llm_fallback_model != models[0]:
            models.append(self.s.llm_fallback_model)  # the same language request, if the first model has no quota left
        deadline = self.pool.clock() + self.s.llm_max_key_wait_seconds
        tried = transient = bad_json = 0
        last = ""
        refused: set[int] = set()  # keys that failed this request for a reason a rest does not cure
        while True:
            slot = model = None
            for candidate in models:
                slot = self.pool.take(candidate, refused)
                if slot is not None:
                    model = candidate
                    break
            if slot is None:
                wait = self.pool.seconds_until_ready(models)
                if wait is None or self.pool.clock() + wait > deadline or len(refused) >= len(self.pool.slots):
                    break
                pause = min(max(wait, 0.2), 30.0)
                self.stats["waited_s"] += pause
                self._sleep(pause)
                continue
            body = payload if model == payload["model"] else {**payload, "model": model}
            tried += 1
            try:
                resp = self._send(body, slot)
            except httpx.HTTPError as e:
                self.pool.park(slot, COOLDOWN_NETWORK)
                refused.add(slot.index)
                last = f"key {slot.index}: {e.__class__.__name__}"
                transient += 1
                if transient >= MAX_TRANSIENT_FAILURES:
                    break
                continue
            if resp.status_code == 413 or (resp.status_code == 429 and "Request too large" in resp.text):
                # the request itself is bigger than the per-minute allowance: no other key would take it either
                raise LLMProviderError(f"The request is too large for {model}")
            if resp.status_code == 429:
                wait = parse_retry_after(resp.text) or COOLDOWN_RATE_LIMIT_UNKNOWN
                org = re.search(r"org_\w+", resp.text)
                self.pool.park(slot, wait + 1, model, org.group(0) if org else None)
                last = f"key {slot.index}: rate limited"
                continue
            if resp.status_code in (401, 403):
                self.pool.park(slot, COOLDOWN_AUTH)
                refused.add(slot.index)
                last = f"key {slot.index}: rejected (HTTP {resp.status_code})"
                continue
            if resp.status_code >= 500:
                self.pool.park(slot, COOLDOWN_NETWORK)
                refused.add(slot.index)
                last = f"key {slot.index}: HTTP {resp.status_code}"
                transient += 1
                if transient >= MAX_TRANSIENT_FAILURES:
                    break
                continue
            if resp.status_code == 400 and "json_validate_failed" in resp.text and bad_json < 2:
                bad_json += 1  # the model now and then writes broken JSON: ask again
                last = "the model returned invalid JSON"
                continue
            if resp.status_code >= 400:  # a bad request or unknown model is not the key's fault: do not rotate
                raise LLMProviderError(f"Groq returned HTTP {resp.status_code} for model {model}")
            try:
                content = resp.json()["choices"][0]["message"]["content"]
            except (KeyError, IndexError, ValueError) as e:
                raise LLMProviderError("Groq response had an unexpected shape") from e
            if not content:
                raise LLMProviderError("Groq returned an empty message")
            self.stats[f"served:{model}"] += 1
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
