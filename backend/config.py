"""Application configuration loaded from environment variables."""

from functools import lru_cache
from pathlib import Path
from typing import Any, Literal
from urllib.parse import parse_qs, urlencode, urlparse, urlunparse

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _normalize_async_postgres_url(url: str) -> str:
    """Convert standard postgres/postgresql URLs to asyncpg-compatible URLs."""
    parsed = urlparse(url)
    scheme = parsed.scheme
    if scheme in ("postgres", "postgresql"):
        scheme = "postgresql+asyncpg"
    elif scheme == "postgresql+psycopg2":
        scheme = "postgresql+asyncpg"

    query_params = parse_qs(parsed.query, keep_blank_values=True)
    # Strip psycopg2/libpq-only parameters that asyncpg rejects
    for unsupported in ("channel_binding", "gssencmode", "target_session_attrs"):
        query_params.pop(unsupported, None)

    # asyncpg expects `ssl=require` rather than `sslmode=require`
    if "sslmode" in query_params:
        ssl_val = query_params.pop("sslmode")[0]
        if ssl_val in ("require", "verify-ca", "verify-full", "prefer"):
            query_params["ssl"] = ["require"]
    new_query = urlencode(query_params, doseq=True)
    return urlunparse(parsed._replace(scheme=scheme, query=new_query))


def _normalize_sync_postgres_url(url: str) -> str:
    """Convert postgres URLs to psycopg2-compatible sync URLs for Alembic."""
    parsed = urlparse(url)
    scheme = parsed.scheme
    if scheme in ("postgres", "postgresql", "postgresql+asyncpg"):
        scheme = "postgresql+psycopg2"

    query_params = parse_qs(parsed.query, keep_blank_values=True)
    if "ssl" in query_params and "sslmode" not in query_params:
        ssl_val = query_params.pop("ssl")[0]
        if ssl_val == "require":
            query_params["sslmode"] = ["require"]
    new_query = urlencode(query_params, doseq=True)
    return urlunparse(parsed._replace(scheme=scheme, query=new_query))


class Settings(BaseSettings):
    """Centralized, portable configuration for the research agent."""

    model_config = SettingsConfigDict(
        env_file=str(PROJECT_ROOT / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # Application
    app_name: str = "Autonomous Research Agent"
    app_env: Literal["development", "staging", "production", "test"] = "development"
    debug: bool = False
    log_level: str = "INFO"
    host: str = "127.0.0.1"
    port: int = 8000

    # Database
    database_url: str = ""
    sqlite_db_path: str = "data/research_dev.db"
    db_echo: bool = False

    # Sarvam AI (never hardcode unverified model identifiers)
    sarvam_api_key: str = ""
    sarvam_model: str = ""
    sarvam_base_url: str = "https://api.sarvam.ai/v2"
    sarvam_reasoning_effort: str = "low"
    sarvam_timeout_seconds: int = Field(default=45, ge=5, le=300)
    sarvam_max_retries: int = Field(default=2, ge=0, le=5)
    sarvam_reasoning_effort: Literal["none", "low", "medium", "high", "max"] = "none"
    sarvam_max_tokens: int = Field(default=2048, ge=256, le=16384)

    # Optional external API tokens
    github_token: str = ""

    # Optional external API tokens
    github_token: str = ""

    # Browser Automation (Playwright Chromium, isolated from user's Chrome)
    browser_profile_dir: str = "browser_data/chromium_profile"
    browser_headless: bool = True
    browser_max_concurrent_tabs: int = Field(default=3, ge=1, le=5)
    browser_navigation_timeout_ms: int = Field(default=30000, ge=5000, le=120000)
    browser_action_timeout_ms: int = Field(default=15000, ge=2000, le=60000)
    browser_download_dir: str = "browser_data/downloads"

    # Research & Tool Limits
    max_concurrent_requests: int = Field(default=4, ge=1, le=16)
    default_tool_timeout_seconds: int = Field(default=30, ge=5, le=180)
    max_page_text_chars: int = Field(default=24000, ge=2000, le=100000)
    request_rate_limit_seconds: float = Field(default=1.0, ge=0.1, le=30.0)

    # Autonomous Research Loop & Experimentation Limits (24-hour hackathon defaults)
    research_max_iterations: int = Field(default=8, ge=1, le=50)
    research_max_execution_seconds: int = Field(default=300, ge=30, le=3600)
    research_per_source_limit: int = Field(default=4, ge=1, le=20)
    experiment_timeout_seconds: int = Field(default=15, ge=2, le=120)
    experiment_max_output_bytes: int = Field(default=500000, ge=10000, le=5000000)
    kaggle_max_download_mb: int = Field(default=25, ge=1, le=200)

    @field_validator("sarvam_reasoning_effort", mode="before")
    @classmethod
    def normalize_reasoning_effort(cls, v: Any) -> str:
        if v is None or str(v).strip() == "":
            return "none"
        return str(v).strip().lower()

    @field_validator("log_level")
    @classmethod
    def validate_log_level(cls, v: str) -> str:
        allowed = {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
        upper = v.strip().upper()
        if upper not in allowed:
            raise ValueError(f"LOG_LEVEL must be one of {sorted(allowed)}")
        return upper

    @field_validator("sarvam_reasoning_effort")
    @classmethod
    def validate_reasoning_effort(cls, v: str) -> str:
        allowed = {"", "none", "low", "medium", "high", "max"}
        lower = v.strip().lower()
        if lower not in allowed:
            raise ValueError(f"SARVAM_REASONING_EFFORT must be one of {sorted(allowed)}")
        return lower

    def resolve_path(self, relative_or_path: str) -> Path:
        """Resolve a path relative to PROJECT_ROOT if not already absolute."""
        p = Path(relative_or_path)
        if p.is_absolute():
            return p
        return (PROJECT_ROOT / p).resolve()

    @property
    def resolved_sqlite_path(self) -> Path:
        return self.resolve_path(self.sqlite_db_path)

    @property
    def resolved_browser_profile_dir(self) -> Path:
        return self.resolve_path(self.browser_profile_dir)

    @property
    def resolved_browser_download_dir(self) -> Path:
        return self.resolve_path(self.browser_download_dir)

    @property
    def is_neon_configured(self) -> bool:
        return bool(self.database_url.strip())

    @property
    def db_mode(self) -> Literal["neon_postgres", "sqlite_dev"]:
        return "neon_postgres" if self.is_neon_configured else "sqlite_dev"

    @property
    def effective_database_url(self) -> str:
        """Async SQLAlchemy database URL (Neon PostgreSQL or explicit SQLite fallback)."""
        raw = self.database_url.strip()
        if raw:
            if raw.startswith("sqlite"):
                return raw
            return _normalize_async_postgres_url(raw)
        sqlite_path = self.resolved_sqlite_path
        sqlite_path.parent.mkdir(parents=True, exist_ok=True)
        return f"sqlite+aiosqlite:///{sqlite_path.as_posix()}"

    @property
    def sync_database_url(self) -> str:
        """Sync SQLAlchemy URL used by Alembic migrations."""
        raw = self.database_url.strip()
        if raw:
            if raw.startswith("sqlite+aiosqlite:///"):
                return raw.replace("sqlite+aiosqlite:///", "sqlite:///", 1)
            if raw.startswith("sqlite"):
                return raw
            return _normalize_sync_postgres_url(raw)
        sqlite_path = self.resolved_sqlite_path
        sqlite_path.parent.mkdir(parents=True, exist_ok=True)
        return f"sqlite:///{sqlite_path.as_posix()}"

    @property
    def is_sarvam_configured(self) -> bool:
        return bool(self.sarvam_api_key.strip() and self.sarvam_model.strip())


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings instance."""
    return Settings()
