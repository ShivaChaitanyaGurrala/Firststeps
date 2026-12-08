import os

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    tmdb_api_token: str = ""
    database_url: str = "postgresql+psycopg2://tmdb_app:tmdb_local_dev_pw@localhost:5432/tmdb_local"
    log_level: str = "INFO"

    # Distributed tracing only (tracing.py): data_service records a span
    # ONLY when a caller forwards LangSmith trace headers, into the caller's
    # project. It never starts root traces of its own.
    langsmith_tracing: bool = False
    langsmith_api_key: str = ""


settings = Settings()

# The LangSmith SDK reads os.environ, not Settings. No LANGSMITH_PROJECT:
# the caller's project arrives in the `baggage` header.
if settings.langsmith_tracing:
    os.environ.setdefault("LANGSMITH_TRACING", "true")
    os.environ.setdefault("LANGSMITH_API_KEY", settings.langsmith_api_key)
