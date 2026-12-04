"""Central runtime settings. Every tunable lives here; env vars use the QIRAT_ prefix."""
from __future__ import annotations

import os
import re
from decimal import Decimal
from functools import cached_property, lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


ENV_FILE = Path(__file__).resolve().parents[1] / ".env"  # backend/.env (gitignored)


def load_groq_keys(env_file: Path | None = ENV_FILE) -> list[str]:
    """GROQ_API_KEY_1..N (and a bare GROQ_API_KEY) from backend/.env and the environment, in numeric order."""
    found: dict[int, str] = {}
    pat = re.compile(r"GROQ_API_KEY(?:_(\d+))?")
    if env_file and env_file.is_file():
        for line in env_file.read_text(encoding="utf-8").splitlines():
            name, _, value = line.partition("=")
            m = pat.fullmatch(name.strip())
            if m and value.strip():
                found[int(m.group(1) or 0)] = value.strip().strip(chr(34)).strip(chr(39))
    for name, value in os.environ.items():
        m = pat.fullmatch(name)
        if m and value:
            found[int(m.group(1) or 0)] = value
    return [found[i] for i in sorted(found)]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="QIRAT_", env_file=ENV_FILE, extra="ignore")

    database_url: str = "sqlite:///./var/qirat.db"
    currency: str = "AED"
    vat_rate: Decimal = Decimal("0.05")
    # A gold rate older than this is refused by the pricing engine (None = no limit).
    max_rate_age_hours: float | None = 36.0
    # Re-price when the 24K rate moves by more than this fraction since the quote.
    reprice_threshold_pct: Decimal = Decimal("1.0")
    # Spec confidence thresholds.
    ask_below_confidence: float = 0.6
    flag_below_confidence: float = 0.75
    # Privacy.
    retention_days: int = 30
    # LLM (one provider behind app.llm.base.LLMProvider; swap via QIRAT_LLM_PROVIDER).
    llm_provider: str = "fake"  # fake | groq
    llm_primary_model: str = "openai/gpt-oss-120b"
    llm_fallback_model: str = "openai/gpt-oss-20b"
    llm_vision_model: str = "qwen/qwen3.8-27b"  # reads photos; the Llama vision models are gone from this Groq account
    llm_request_timeout_seconds: float = 20.0
    llm_max_retries: int = 2
    groq_api_key: str | None = None  # legacy single key; GROQ_API_KEY_1..N are preferred (see groq_keys)
    groq_keys_extra: list[str] = []
    groq_base_url: str = "https://api.groq.com/openai/v1"
    # Customer-facing wording written by the LLM (numbers still injected by code; falls back to templates). OFF by default: the
    # number check cannot stop a rewrite from inventing a claim ("you have a budget in mind", "sure, I'll show you our designs"),
    # so what the customer reads is built by code from what was actually recorded and done. The LLM only reads their messages.
    llm_talk: bool = False
    # When every key is rate limited, wait this long for one to come back before answering with the rules alone.
    llm_max_key_wait_seconds: float = 6.0
    # Preview (never blocks a quote).
    preview_provider: str = "offline_demo"  # offline_demo | comfyui | none
    preview_timeout_seconds: float = 20.0
    comfyui_base_url: str = "http://127.0.0.1:8188"
    comfyui_checkpoint: str = "sd_xl_base_1.0.safetensors"
    comfyui_denoise_strength: float = 0.75
    comfyui_steps: int = 28
    comfyui_cfg_scale: float = 7.0
    comfyui_poll_interval_seconds: float = 1.5
    # Planner: let the LLM choose among the legal next moves (off = deterministic default order).
    planner_use_llm: bool = True
    planner_max_steps: int = 40
    # Jeweller API: shared-secret placeholder for real auth. CHANGE IN ANY NON-DEV DEPLOYMENT.
    jeweller_token: str = "dev-token"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    # Quote PDF / shop identity.
    shop_name: str = "Qirat Jewellers"
    pdf_font_path: str | None = None  # a TTF with Arabic glyphs; auto-detected if unset
    quote_valid_days: int = 3
    # Background maintenance (reminders, rate watches, retention purge). 0 = off; run it from cron/CLI instead.
    maintenance_interval_seconds: int = 0
    # Matching.
    match_auto_select_threshold: float = 0.72
    match_top_n: int = 3
    # Stock-or-custom choice: after stock matching, ask the customer whether they want stock options, a custom quote or both.
    # Turn it off to keep the plain single-quote path for every case.
    stock_choice_enabled: bool = True
    # before a custom quote is prepared, read the details back and ask 'is that right, and is the budget fixed?' (planner/confirm.py)
    confirm_before_quote_enabled: bool = True
    stock_choice_min_score: float = 0.60  # a stock piece scoring lower is not "similar" enough to offer
    stock_choice_max_options: int = 3
    stock_browse_page_size: int = 10  # explicit collection browsing is broader than a stock-choice shortlist
    # Files.
    media_dir: str = "./var/media"
    # Local, development-only endpoint for exporting test conversations into the repository.
    test_recorder_enabled: bool = False
    # Hosting. All off by default; Dockerfile.vercel turns them on.
    demo_seed: bool = False  # fill an empty database with the sample price book, stock and gold rates on startup
    static_dir: str | None = None  # a built frontend to serve from this process (one URL for app and API)
    rate_limit_per_minute: int = 0  # customer messages per client address; 0 = off


    @cached_property
    def groq_keys(self) -> list[str]:
        keys = load_groq_keys()
        if self.groq_api_key and self.groq_api_key not in keys:
            keys.insert(0, self.groq_api_key)
        return [*keys, *self.groq_keys_extra]


@lru_cache
def get_settings() -> Settings:
    return Settings()
