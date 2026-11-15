"""Central runtime settings. Every tunable lives here; env vars use the QIRAT_ prefix."""
from __future__ import annotations

from decimal import Decimal
from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="QIRAT_", env_file=".env", extra="ignore")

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
    llm_vision_model: str = "meta-llama/llama-4-scout-17b-16e-instruct"
    llm_request_timeout_seconds: float = 20.0
    llm_max_retries: int = 2
    groq_api_key: str | None = None
    groq_base_url: str = "https://api.groq.com/openai/v1"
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
    planner_use_llm: bool = False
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
    # Files.
    media_dir: str = "./var/media"


@lru_cache
def get_settings() -> Settings:
    return Settings()
