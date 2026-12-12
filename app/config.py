from __future__ import annotations

import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parents[1]
load_dotenv(BASE_DIR / ".env")

def _bool(name: str, default: bool = False) -> bool:
    val = os.getenv(name)
    if val is None:
        return default
    return val.strip().lower() in {"1", "true", "yes", "on"}


class Settings:
    app_env: str = os.getenv("APP_ENV", "development")
    secret_key: str = os.getenv("SECRET_KEY", "change-me-to-a-random-string")
    database_url: str = os.getenv("DATABASE_URL", f"sqlite:///{(BASE_DIR / 'data' / 'job_hunter.db').as_posix()}")
    enable_background_scan: bool = _bool("ENABLE_BACKGROUND_SCAN", False)
    scan_cron_hour: int = int(os.getenv("SCAN_CRON_HOUR", "9"))
    scan_cron_minute: int = int(os.getenv("SCAN_CRON_MINUTE", "0"))

    llm_provider: str = os.getenv("LLM_PROVIDER", "mock").strip().lower()

    openai_api_key: str = os.getenv("OPENAI_API_KEY", "")
    openai_model: str = os.getenv("OPENAI_MODEL", "gpt-4o-mini")

    anthropic_api_key: str = os.getenv("ANTHROPIC_API_KEY", "")
    anthropic_model: str = os.getenv("ANTHROPIC_MODEL", "claude-3-5-haiku-latest")

    gemini_api_key: str = os.getenv("GEMINI_API_KEY", "")
    gemini_model: str = os.getenv("GEMINI_MODEL", "gemini-1.5-flash")

    jsearch_api_key: str = os.getenv("JSEARCH_API_KEY", "")
    jsearch_api_host: str = os.getenv("JSEARCH_API_HOST", "jsearch.p.rapidapi.com")

    adzuna_app_id: str = os.getenv("ADZUNA_APP_ID", "")
    adzuna_app_key: str = os.getenv("ADZUNA_APP_KEY", "")
    adzuna_country: str = os.getenv("ADZUNA_COUNTRY", "us")

    serpapi_api_key: str = os.getenv("SERPAPI_API_KEY", "")

    @property
    def has_aggregator(self) -> bool:
        return bool(self.jsearch_api_key or (self.adzuna_app_id and self.adzuna_app_key) or self.serpapi_api_key)


settings = Settings()
