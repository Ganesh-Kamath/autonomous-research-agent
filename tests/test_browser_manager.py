"""Tests for BrowserManager access detection, profile status, and resource bounds."""

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from backend.browser.manager import BrowserManager


def test_profile_status_isolated(tmp_path: Path) -> None:
    profile = tmp_path / "isolated_profile"
    manager = BrowserManager(profile_dir=profile, download_dir=tmp_path / "dl", max_concurrent_tabs=3)
    status = manager.get_profile_status()
    assert status["profile_initialized"] is False
    assert status["browser_running"] is False
    assert status["max_concurrent_tabs"] == 3

    profile.mkdir(parents=True)
    (profile / "Cookies").write_text("dummy", encoding="utf-8")
    assert manager.get_profile_status()["profile_initialized"] is True


@pytest.mark.asyncio
async def test_detect_captcha_and_login_walls(tmp_path: Path) -> None:
    manager = BrowserManager(profile_dir=tmp_path / "p", download_dir=tmp_path / "d")

    captcha_page = MagicMock()
    captcha_page.url = "https://www.google.com/sorry/index"
    captcha_page.content = AsyncMock(return_value="<html><body>Please verify you are human (reCAPTCHA)</body></html>")
    issue = await manager.detect_access_issues(captcha_page, status_code=200)
    assert issue.captcha_detected is True

    login_page = MagicMock()
    login_page.url = "https://www.linkedin.com/uas/login"
    login_page.content = AsyncMock(return_value="<html><body><input type='password'/></body></html>")
    login_issue = await manager.detect_access_issues(login_page, status_code=200)
    assert login_issue.login_required is True

    restricted_page = MagicMock()
    restricted_page.url = "https://example.com/private"
    restricted_page.content = AsyncMock(return_value="<html><body>Access Denied</body></html>")
    restricted_issue = await manager.detect_access_issues(restricted_page, status_code=403)
    assert restricted_issue.restricted_access is True
