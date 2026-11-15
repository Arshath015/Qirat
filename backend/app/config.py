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
    # Preview.
    preview_timeout_seconds: float = 20.0


@lru_cache
def get_settings() -> Settings:
    return Settings()
