"""
CivicLens Backend — Configuration
Loads environment variables via pydantic-settings.
"""

from pydantic_settings import BaseSettings
from functools import lru_cache
from pydantic import SecretStr


class Settings(BaseSettings):
    # Supabase
    supabase_url: str
    supabase_anon_key: str
    supabase_service_role_key: str
    civiclens_database_url: SecretStr | None = None

    # Accepted for compatibility with existing backend .env files.
    gemini_api_key: str = ""
    groq_api_key: SecretStr | None = None

    # Server
    host: str = "0.0.0.0"
    port: int = 8000

    # AI confidence threshold (FR-AI2: below this → Low-Confidence queue)
    ai_confidence_threshold: float = 0.6

    # API Rate Limiting (FR-T3 / NFR-7)
    rate_limit_enabled: bool = True
    trust_proxy_headers: bool = False
    rate_limit_submit_user: int = 8
    rate_limit_submit_ip: int = 25
    rate_limit_submit_window_seconds: int = 600
    rate_limit_ai_per_minute: int = 10
    rate_limit_citizen_action_per_minute: int = 20
    rate_limit_staff_per_minute: int = 60
    rate_limit_read_per_minute: int = 120

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8"}


@lru_cache()
def get_settings() -> Settings:
    return Settings()
