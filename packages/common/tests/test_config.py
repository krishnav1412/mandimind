from __future__ import annotations

import pytest
from pydantic import SecretStr, ValidationError

from mandimind.common.config import DEV_DATABASE_URL, Settings


def test_defaults_point_at_local_compose_db() -> None:
    s = Settings(_env_file=None)
    assert s.database_url.get_secret_value() == DEV_DATABASE_URL
    assert s.llm_model is None  # set explicitly in M4; never defaulted in code


def test_api_keys_are_secret_and_optional() -> None:
    s = Settings(_env_file=None, datagovin_api_key=SecretStr("k-123456"))
    assert "k-123456" not in repr(s)
    assert Settings(_env_file=None).datagovin_api_key is None
    assert Settings(_env_file=None).ee_project is None


def test_database_url_is_never_rendered_in_repr() -> None:
    s = Settings(_env_file=None, database_url=SecretStr("postgresql+asyncpg://u:hunter2@h/db"))
    assert "hunter2" not in repr(s)
    assert "hunter2" not in s.model_dump_json()


def test_rejects_sync_driver() -> None:
    with pytest.raises(ValidationError, match="asyncpg"):
        Settings(_env_file=None, database_url=SecretStr("postgresql://u:p@h/db"))


def test_prod_refuses_dev_credentials() -> None:
    with pytest.raises(ValidationError, match="dev credentials"):
        Settings(_env_file=None, env="prod")


def test_reads_prefixed_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MM_LOG_LEVEL", "DEBUG")
    monkeypatch.setenv("MM_CORS_ORIGINS", '["https://mandimind.example"]')
    s = Settings(_env_file=None)
    assert s.log_level == "DEBUG"
    assert s.cors_origins == ["https://mandimind.example"]
