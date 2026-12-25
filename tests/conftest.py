"""Shared pytest fixtures using an isolated temporary SQLite database."""

from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.config import get_settings
from backend.database.session import close_db
from backend.main import create_app


@pytest.fixture(autouse=True)
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Generator[Path, None, None]:
    """Ensure every test runs with isolated SQLite DB and browser_data paths."""
    db_file = tmp_path / "test_research.db"
    profile_dir = tmp_path / "browser_profile"
    download_dir = tmp_path / "downloads"

    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("SQLITE_DB_PATH", str(db_file))
    monkeypatch.setenv("BROWSER_PROFILE_DIR", str(profile_dir))
    monkeypatch.setenv("BROWSER_DOWNLOAD_DIR", str(download_dir))
    monkeypatch.setenv("SARVAM_API_KEY", "")
    monkeypatch.setenv("SARVAM_MODEL", "")

    get_settings.cache_clear()
    yield tmp_path
    get_settings.cache_clear()


@pytest.fixture()
def client(isolated_env: Path) -> Generator[TestClient, None, None]:
    """Provide a FastAPI TestClient with lifespan initialized."""
    app = create_app()
    with TestClient(app) as test_client:
        yield test_client
    # Reset async engine between tests
    import asyncio
    asyncio.run(close_db())
