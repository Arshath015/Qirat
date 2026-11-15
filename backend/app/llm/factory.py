from __future__ import annotations

from app.config import Settings, get_settings

from .base import LLMProvider
from .fake import FakeLLM
from .groq import GroqProvider


def get_llm(settings: Settings | None = None) -> LLMProvider:
    s = settings or get_settings()
    if s.llm_provider == "groq":
        return GroqProvider(s)
    if s.llm_provider == "fake":
        return FakeLLM()
    raise ValueError(f"Unknown QIRAT_LLM_PROVIDER {s.llm_provider!r}")
