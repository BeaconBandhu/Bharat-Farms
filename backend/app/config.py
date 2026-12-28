"""Runtime configuration, loaded from environment / .env file."""
from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        protected_namespaces=(),
    )

    # --- OpenAI ---
    openai_api_key: str = ""
    openai_stt_model: str = "gpt-transcribe"
    openai_vision_model: str = "gpt-6-luna"
    openai_chat_model: str = "gpt-6-luna"

    # --- External data sources ---
    data_gov_in_api_key: str = ""
    openweather_api_key: str = ""
    # Agromonitoring (agromonitoring.com) needs its OWN key (an OpenWeather key is
    # NOT accepted). Falls back to openweather_api_key only as a best-effort try.
    agro_api_key: str = ""
    # Crop disease identification (kindwise.com, crop.health product).
    kindwise_api_key: str = ""
    nominatim_user_agent: str = "BharatFarms/1.0 (you@example.com)"

    # --- Infra ---
    database_url: str = "sqlite:///./bharatfarms.db"
    cors_allow_origins: str = "*"
    request_timeout_seconds: int = 30
    # Run the in-process daily refresh (APScheduler). Recommended on Render's
    # single web service; set false if you drive refreshes with an external cron.
    enable_scheduler: bool = False
    # Optional shared secret to guard POST /api/admin/refresh.
    admin_token: str = ""
    # Serverless (Vercel): background tasks don't survive the response, so run the
    # plot-analysis pipeline synchronously when the report is first requested.
    inline_analysis: bool = False

    @property
    def sqlalchemy_url(self) -> str:
        """Hosted Postgres hands out postgres:// URLs; SQLAlchemy needs a driver."""
        url = self.database_url.strip()
        for prefix in ("postgres://", "postgresql://"):
            if url.startswith(prefix):
                return "postgresql+psycopg://" + url[len(prefix):]
        return url

    @property
    def cors_origins_list(self) -> list[str]:
        raw = self.cors_allow_origins.strip()
        if raw == "*" or not raw:
            return ["*"]
        return [o.strip() for o in raw.split(",") if o.strip()]

    @property
    def openai_enabled(self) -> bool:
        return bool(self.openai_api_key)

    @property
    def agro_key(self) -> str:
        # Agromonitoring needs its own key; an OpenWeather key returns 401.
        return self.agro_api_key

    @property
    def data_gov_key(self) -> str:
        # Fall back to data.gov.in's public sample key (rate-limited) so mandi
        # prices work without registration. Set DATA_GOV_IN_API_KEY for your own.
        return self.data_gov_in_api_key or "579b464db66ec23bdd000001cdd3946e44ce4aad7209ff7b23ac571b"


@lru_cache
def get_settings() -> Settings:
    return Settings()
