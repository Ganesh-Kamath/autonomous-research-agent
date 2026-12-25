"""Base classes and schemas for authorised research source adapters."""

import asyncio
import time
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Any

from pydantic import BaseModel, Field

from backend.browser.manager import BrowserManager, NavigationResult


class SourceSearchItem(BaseModel):
    """Normalized search result item from any source adapter."""

    title: str
    url: str
    snippet: str = ""
    source_key: str
    metadata: dict[str, Any] = Field(default_factory=dict)


class SourceSearchResult(BaseModel):
    """Structured search response from a source adapter."""

    ok: bool = True
    source_key: str
    query: str
    items: list[SourceSearchItem] = Field(default_factory=list)
    access_status: str = "accessible"
    warnings: list[str] = Field(default_factory=list)
    error: str | None = None


class SourceAccessReport(BaseModel):
    """Authentication and accessibility check report for a source."""

    source_key: str
    name: str
    base_url: str
    requires_auth: bool
    status: str  # authenticated | accessible | login_required | captcha_detected | restricted | error
    is_authenticated: bool = False
    detail: str = ""
    checked_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class BaseSourceAdapter(ABC):
    """Abstract base class for all authorised research source adapters."""

    key: str
    name: str
    base_url: str
    check_url: str
    requires_auth: bool = False
    rate_limit_seconds: float = 1.0
    supports_official_api: bool = False

    def __init__(self) -> None:
        self._last_request_ts: float = 0.0
        self._rate_lock = asyncio.Lock()

    async def _respect_rate_limit(self) -> None:
        """Enforce polite per-source rate limiting."""
        async with self._rate_lock:
            now = time.monotonic()
            elapsed = now - self._last_request_ts
            if elapsed < self.rate_limit_seconds:
                await asyncio.sleep(self.rate_limit_seconds - elapsed)
            self._last_request_ts = time.monotonic()

    @abstractmethod
    def build_search_url(self, query: str, **kwargs: Any) -> str:
        """Construct the search URL for this source."""

    def _classify_navigation_issue(self, nav: NavigationResult) -> tuple[str, bool, str]:
        """Classify navigation result into (status, is_authenticated, detail)."""
        if nav.access_issue.captcha_detected:
            return "captcha_detected", False, nav.access_issue.reason
        if nav.access_issue.restricted_access:
            return "restricted", False, nav.access_issue.reason
        if nav.access_issue.login_required:
            return "login_required", False, nav.access_issue.reason
        if not nav.ok:
            return "error", False, nav.error or "Navigation failed"
        return "accessible", False, f"Reached {nav.final_url}"

    async def check_access(self, browser: BrowserManager) -> SourceAccessReport:
        """Verify whether this source is accessible/authenticated in the isolated browser profile."""
        await self._respect_rate_limit()
        try:
            async with browser.acquire_page() as page:
                nav = await browser.navigate(page, self.check_url)
                status, is_auth, detail = self._classify_navigation_issue(nav)
                if status == "accessible":
                    is_auth = await self._detect_authenticated_session(page)
                    if is_auth:
                        status = "authenticated"
                        detail = f"Authenticated session active on {self.name}"
                    elif self.requires_auth:
                        status = "login_required"
                        detail = f"Not signed in to {self.name}; manual login recommended via /api/browser/setup"
                return SourceAccessReport(
                    source_key=self.key,
                    name=self.name,
                    base_url=self.base_url,
                    requires_auth=self.requires_auth,
                    status=status,
                    is_authenticated=is_auth,
                    detail=detail,
                )
        except Exception as exc:
            return SourceAccessReport(
                source_key=self.key,
                name=self.name,
                base_url=self.base_url,
                requires_auth=self.requires_auth,
                status="error",
                is_authenticated=False,
                detail=f"{type(exc).__name__}: {exc}",
            )

    async def _detect_authenticated_session(self, page: Any) -> bool:
        """Override in subclasses to detect signed-in UI markers."""
        return False

    @abstractmethod
    async def search(
        self,
        query: str,
        browser: BrowserManager,
        limit: int = 10,
        **kwargs: Any,
    ) -> SourceSearchResult:
        """Execute a search against this source and return normalized items."""

    def descriptor(self) -> dict[str, Any]:
        """Public metadata descriptor for API responses."""
        return {
            "key": self.key,
            "name": self.name,
            "base_url": self.base_url,
            "requires_auth": self.requires_auth,
            "rate_limit_seconds": self.rate_limit_seconds,
            "supports_official_api": self.supports_official_api,
        }
