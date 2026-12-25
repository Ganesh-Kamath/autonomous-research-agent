"""Tests for application configuration and portability."""

import pytest

from backend.config import Settings, get_settings


def test_sqlite_fallback_mode_by_default() -> None:
    settings = get_settings()
    assert settings.is_neon_configured is False
    assert settings.db_mode == "sqlite_dev"
    assert settings.effective_database_url.startswith("sqlite+aiosqlite:///")
    assert settings.sync_database_url.startswith("sqlite:///")


def test_neon_url_normalization(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://user:pass@ep-demo.us-east-2.aws.neon.tech/neondb?sslmode=require&channel_binding=require",
    )
    get_settings.cache_clear()
    settings = get_settings()
    assert settings.is_neon_configured is True
    assert settings.db_mode == "neon_postgres"
    assert settings.effective_database_url.startswith("postgresql+asyncpg://")
    assert "ssl=require" in settings.effective_database_url
    assert "channel_binding" not in settings.effective_database_url
    assert settings.sync_database_url.startswith("postgresql+psycopg2://")
    assert "sslmode=require" in settings.sync_database_url


def test_sarvam_not_configured_by_default() -> None:
    settings = Settings(sarvam_api_key="", sarvam_model="")
    assert settings.is_sarvam_configured is False
    assert settings.sarvam_reasoning_effort == "none"


def test_invalid_log_level_rejected() -> None:
    with pytest.raises(ValueError, match="LOG_LEVEL"):
        Settings(log_level="VERBOSE")
