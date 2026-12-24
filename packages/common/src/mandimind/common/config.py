"""Typed settings, read from environment variables (prefix ``MM_``) and an optional ``.env`` file.

Every tunable value lives here so nothing is hardcoded in the services. The LLM model name in
particular is configuration, never a literal in code (see CLAUDE.md).
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

#: Credentials of the throwaway local Docker Compose database. Fine for dev; refused in prod.
DEV_DATABASE_URL = "postgresql+asyncpg://mandimind:mandimind@localhost:5432/mandimind"


class Settings(BaseSettings):
    """Runtime configuration shared by the API, pipelines and offline jobs."""

    model_config = SettingsConfigDict(
        env_prefix="MM_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    env: Literal["dev", "test", "prod"] = "dev"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_json: bool = True

    database_url: SecretStr = Field(
        default=SecretStr(DEV_DATABASE_URL),
        description="SQLAlchemy async URL, e.g. postgresql+asyncpg://user:pass@host:5432/db",
    )
    db_connect_timeout_s: float = Field(default=2.0, gt=0, le=30)

    data_dir: Path = Path("data")
    #: Versioned, reviewed configuration (commodity names, aliases, mandi selection, seasons).
    config_dir: Path = Path("config")
    cors_origins: list[str] = ["http://localhost:3000"]

    #: Sent on every outbound request so data providers can see who is calling and why.
    http_user_agent: str = (
        "MandiMind/0.1 (academic research; +https://github.com/krishnav1412/mandimind)"
    )
    #: data.gov.in Open Government Data API key (free registration). Without it the public
    #: sample key is used, which returns at most 10 rows per call: enough to test, not to backfill.
    datagovin_api_key: SecretStr | None = None
    #: Google Cloud project registered for Earth Engine. NDVI fetching is skipped when unset.
    ee_project: str | None = None
    mlflow_tracking_uri: str = "http://localhost:5000"

    #: Claude model used by the policy agent (Milestone 4). Must come from config, never code.
    llm_model: str | None = None

    #: Git commit the running build came from; injected at Docker build time.
    git_sha: str | None = None

    @model_validator(mode="after")
    def _check_database_url(self) -> Self:
        url = self.database_url.get_secret_value()
        if not url.startswith("postgresql+asyncpg://"):
            msg = "MM_DATABASE_URL must use the postgresql+asyncpg:// driver"
            raise ValueError(msg)
        if self.env == "prod" and url == DEV_DATABASE_URL:
            msg = "MM_DATABASE_URL still has the local dev credentials; set a real one for prod"
            raise ValueError(msg)
        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Process-wide settings, read once."""
    return Settings()
