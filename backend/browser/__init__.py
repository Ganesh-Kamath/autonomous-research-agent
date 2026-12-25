"""Browser automation package built on Playwright Chromium."""

from backend.browser.manager import (
    AccessIssue,
    BrowserManager,
    NavigationResult,
    get_browser_manager,
)

__all__ = [
    "BrowserManager",
    "NavigationResult",
    "AccessIssue",
    "get_browser_manager",
]
