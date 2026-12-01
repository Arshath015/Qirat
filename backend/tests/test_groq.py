"""Groq adapter and key pool, against a mocked transport (no network, no real keys)."""
import json

import httpx
import pytest

from app.config import Settings, load_groq_keys
from app.llm.base import LLMProviderError
from app.llm.groq import KeyPool, GroqProvider, parse_retry_after

SECRETS = ["gsk_SECRET_ONE", "gsk_SECRET_TWO", "gsk_SECRET_THREE"]


def provider(handler, keys=SECRETS, clock=None):
    calls = []

    def wrapped(request: httpx.Request):
        key = request.headers["authorization"].removeprefix("Bearer ")
        calls.append((SECRETS.index(key) + 1, json.loads(request.content)))
        return handler(SECRETS.index(key) + 1, request)

    pool = KeyPool(keys, clock=clock or (lambda: 0.0))
    p = GroqProvider(Settings(), pool=pool, client=httpx.Client(transport=httpx.MockTransport(wrapped)))
    return p, calls, pool


def ok(text='{"ok": true}'):
    return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})


def test_uses_the_first_key_and_stays_on_it():
    p, calls, _ = provider(lambda i, r: ok())
    for _ in range(3):
        p.generate_json("s", "u")
    assert [k for k, _ in calls] == [1, 1, 1]  # fixed priority, not round-robin


def test_rate_limited_key_is_parked_and_the_next_key_serves():
    now = [0.0]
    p, calls, pool = provider(
        lambda i, r: httpx.Response(429, text="Rate limit. Please try again in 2m30.5s.") if i == 1 and now[0] < 150 else ok(),
        clock=lambda: now[0])
    assert p.generate_json("s", "u") == '{"ok": true}'
    assert [k for k, _ in calls] == [1, 2]
    assert list(pool.slots[0].model_until.values()) == [pytest.approx(151.5)]  # Groq's own hint, not a guess
    calls.clear()
    p.generate_json("s", "u")
    assert [k for k, _ in calls] == [2]  # key 1 is skipped with NO request while it is known to be exhausted
    now[0] = 200.0
    calls.clear()
    p.generate_json("s", "u")
    assert [k for k, _ in calls] == [1]  # and comes back by itself


def test_rejected_key_is_parked_for_an_hour():
    p, calls, pool = provider(lambda i, r: httpx.Response(401, text="bad key") if i == 1 else ok())
    p.generate_json("s", "u")
    assert pool.slots[0].until == 3600.0 and [k for k, _ in calls] == [1, 2]


def test_a_bad_request_is_not_the_keys_fault_and_does_not_rotate():
    p, calls, pool = provider(lambda i, r: httpx.Response(400, text="model_not_found"))
    with pytest.raises(LLMProviderError, match="HTTP 400"):
        p.generate_json("s", "u")
    assert len(calls) == 1 and all(s.until == 0 for s in pool.slots)


def test_server_errors_rotate_but_one_outage_cannot_park_every_key():
    p, calls, pool = provider(lambda i, r: httpx.Response(503))
    with pytest.raises(LLMProviderError):
        p.generate_json("s", "u")
    assert len(calls) == 3  # capped
    assert all(s.until <= 10.0 for s in pool.slots)  # a blip parks a key only briefly


def test_all_keys_exhausted_fails_fast_without_a_request_and_never_leaks_a_key():
    p, calls, _ = provider(lambda i, r: httpx.Response(429, text="try again in 10m0s"))
    with pytest.raises(LLMProviderError) as e:
        p.generate_json("s", "u")
    assert not any(k in str(e.value) for k in SECRETS)
    calls.clear()
    with pytest.raises(LLMProviderError) as e2:
        p.generate_json("s", "u")
    assert calls == [] and not any(k in str(e2.value) for k in SECRETS)


def test_no_keys_configured_is_a_clear_error():
    p = GroqProvider(Settings(), pool=KeyPool([]), client=httpx.Client(transport=httpx.MockTransport(lambda r: ok())))
    with pytest.raises(LLMProviderError, match="No Groq API key"):
        p.generate_text("s", "u")


def test_reasoning_model_gets_json_mode_low_effort_and_room_to_answer():
    p, calls, _ = provider(lambda i, r: ok())
    p.generate_json("s", "u")
    body = calls[0][1]
    assert body["model"] == "openai/gpt-oss-120b" and body["response_format"] == {"type": "json_object"}
    assert body["reasoning_effort"] == "low" and body["max_completion_tokens"] >= 1000 and body["temperature"] == 0


def test_vision_call_sends_the_image_and_uses_the_vision_model_without_json_mode():
    p, calls, _ = provider(lambda i, r: ok("```json\n{}\n```"))
    p.generate_json("s", "what is this", image=b"\x89PNG", image_mime="image/png")
    body = calls[0][1]
    assert body["model"] == "qwen/qwen3.8-27b" and "response_format" not in body
    parts = body["messages"][1]["content"]
    assert parts[0]["type"] == "text" and parts[1]["image_url"]["url"].startswith("data:image/png;base64,")


def test_temperature_is_passed_through_for_wording():
    p, calls, _ = provider(lambda i, r: ok())
    p.generate_json("s", "u", temperature=0.5)
    assert calls[0][1]["temperature"] == 0.5


def test_empty_message_is_an_error_not_a_silent_blank():
    p, _, _ = provider(lambda i, r: ok(""))
    with pytest.raises(LLMProviderError, match="empty"):
        p.generate_text("s", "u")


def test_parse_retry_after():
    assert parse_retry_after("Please try again in 26m50.496s.") == pytest.approx(1610.496)
    assert parse_retry_after("try again in 7.5s") == 7.5 and parse_retry_after("nothing here") is None


def test_keys_load_from_numbered_env_names_in_order(tmp_path, monkeypatch):
    f = tmp_path / ".env"
    f.write_text("GROQ_API_KEY_2=bbb\nGROQ_API_KEY_1=aaa\nOTHER=x\nGROQ_API_KEY_10=ccc\nGROQ_API_KEY_3=\n")
    for k in list(__import__("os").environ):
        if k.startswith("GROQ_API_KEY"):
            monkeypatch.delenv(k)
    assert load_groq_keys(f) == ["aaa", "bbb", "ccc"]
    monkeypatch.setenv("GROQ_API_KEY_2", "override")
    assert load_groq_keys(f) == ["aaa", "override", "ccc"]


def test_one_models_daily_limit_does_not_block_the_fallback_model():
    def handler(i, request):
        if b'"model":"big"' in request.content.replace(b" ", b""):
            return httpx.Response(429, text="tokens per day. Please try again in 30m0.0s.")
        return ok()
    p, calls, _ = provider(handler)
    with pytest.raises(LLMProviderError):
        p.generate_json("s", "u", model="big")
    calls.clear()
    assert p.generate_json("s", "u", model="small") == '{"ok": true}'  # the same keys still serve the other model
    assert [k for k, _ in calls] == [1]
