"""Reusable Playwright Chromium browser manager with persistent isolated profile."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from playwright.async_api import (
    BrowserContext,
    Page,
    Playwright,
    TimeoutError as PlaywrightTimeoutError,
    async_playwright,
)

from backend.config import get_settings
from backend.utils.security import sanitize_untrusted_text

logger = logging.getLogger(__name__)

_CAPTCHA_MARKERS = (
    "recaptcha",
    "hcaptcha",
    "cf-turnstile",
    "verify you are human",
    "i am not a robot",
    "unusual traffic",
    "captcha",
    "are you a robot",
)

_LOGIN_MARKERS = (
    "/login",
    "/signin",
    "/sign-in",
    "/authwall",
    "/uas/login",
    "accounts.google.com",
    "sign in to continue",
    "log in to continue",
    "join linkedin",
)

_RESTRICTED_MARKERS = (
    "access denied",
    "403 forbidden",
    "request blocked",
    "rate limit exceeded",
    "too many requests",
)


@dataclass
class AccessIssue:
    """Represents a detected login requirement, CAPTCHA, or access restriction."""

    login_required: bool = False
    captcha_detected: bool = False
    restricted_access: bool = False
    reason: str = ""


@dataclass
class NavigationResult:
    """Structured result of navigating to a URL."""

    ok: bool
    url: str
    final_url: str = ""
    status_code: int | None = None
    title: str = ""
    access_issue: AccessIssue = field(default_factory=AccessIssue)
    error: str | None = None


class BrowserManager:
    """
    Manages a single isolated Chromium persistent context.

    Hardware-conscious design:
    - One Chromium browser process at a time.
    - Bounded concurrent tabs via asyncio.Semaphore (default 3).
    - Strict timeouts and automatic tab cleanup.
    - Isolated profile under browser_data/ (never everyday Chrome).
    """

    def __init__(
        self,
        profile_dir: Path | None = None,
        download_dir: Path | None = None,
        headless: bool | None = None,
        max_concurrent_tabs: int | None = None,
        navigation_timeout_ms: int | None = None,
        action_timeout_ms: int | None = None,
    ) -> None:
        settings = get_settings()
        self.profile_dir = profile_dir or settings.resolved_browser_profile_dir
        self.download_dir = download_dir or settings.resolved_browser_download_dir
        self.headless = settings.browser_headless if headless is None else headless
        self.max_concurrent_tabs = max_concurrent_tabs or settings.browser_max_concurrent_tabs
        self.navigation_timeout_ms = navigation_timeout_ms or settings.browser_navigation_timeout_ms
        self.action_timeout_ms = action_timeout_ms or settings.browser_action_timeout_ms

        self._playwright: Playwright | None = None
        self._context: BrowserContext | None = None
        self._tab_semaphore = asyncio.Semaphore(self.max_concurrent_tabs)
        self._lock = asyncio.Lock()
        self._setup_mode_active = False

    @property
    def is_running(self) -> bool:
        return self._context is not None

    @property
    def is_setup_mode(self) -> bool:
        return self._setup_mode_active and self.is_running

    async def start(self, headless: bool | None = None) -> None:
        """Start the persistent Chromium browser context if not already running."""
        async with self._lock:
            target_headless = self.headless if headless is None else headless
            if self._context is not None:
                if self._setup_mode_active != (not target_headless):
                    await self._stop_unlocked()
                else:
                    return

            self.profile_dir.mkdir(parents=True, exist_ok=True)
            self.download_dir.mkdir(parents=True, exist_ok=True)

            self._playwright = await async_playwright().start()
            self._context = await self._playwright.chromium.launch_persistent_context(
                user_data_dir=str(self.profile_dir),
                headless=target_headless,
                accept_downloads=True,
                downloads_path=str(self.download_dir),
                viewport={"width": 1280, "height": 800},
                args=[
                    "--disable-dev-shm-usage",
                    "--no-first-run",
                    "--no-default-browser-check",
                ],
            )
            self._context.set_default_navigation_timeout(self.navigation_timeout_ms)
            self._context.set_default_timeout(self.action_timeout_ms)
            self._setup_mode_active = not target_headless
            logger.info(
                "Browser context started (headless=%s, profile=%s, max_tabs=%d)",
                target_headless,
                self.profile_dir.name,
                self.max_concurrent_tabs,
            )

    async def stop(self) -> None:
        """Close the browser context and Playwright instance cleanly."""
        async with self._lock:
            await self._stop_unlocked()

    async def _stop_unlocked(self) -> None:
        if self._context is not None:
            try:
                await self._context.close()
            except Exception as exc:
                logger.warning("Error closing browser context: %s", exc)
            self._context = None
        if self._playwright is not None:
            try:
                await self._playwright.stop()
            except Exception as exc:
                logger.warning("Error stopping Playwright: %s", exc)
            self._playwright = None
        self._setup_mode_active = False

    async def launch_setup_session(self, urls: list[str] | None = None) -> dict[str, Any]:
        """
        Launch a visible (headed) Chromium window using the isolated profile
        so the user can manually sign in to authorised research sources.
        """
        await self.start(headless=False)
        assert self._context is not None

        opened_urls: list[str] = []
        target_urls = urls or [
            "https://www.google.com",
            "https://github.com/login",
            "https://www.reddit.com/login/",
            "https://www.kaggle.com/account/login",
            "https://www.linkedin.com/login",
        ]
        # Respect hardware tab limit even in setup mode
        for url in target_urls[: self.max_concurrent_tabs]:
            page = await self._context.new_page()
            try:
                await page.goto(url, wait_until="domcontentloaded", timeout=self.navigation_timeout_ms)
                opened_urls.append(url)
            except Exception as exc:
                logger.warning("Setup navigation warning for %s: %s", url, exc)
                opened_urls.append(f"{url} (load warning: {type(exc).__name__})")

        return {
            "status": "setup_browser_open",
            "headless": False,
            "profile_dir": str(self.profile_dir),
            "opened_urls": opened_urls,
            "message": (
                "Visible Chromium profile opened. Sign in manually to the authorised platforms, "
                "then call POST /api/browser/check or close the browser before headless research."
            ),
        }

    @asynccontextmanager
    async def acquire_page(self, headless: bool | None = None) -> AsyncIterator[Page]:
        """Acquire a bounded tab (semaphore-controlled) and close it on exit."""
        await self._tab_semaphore.acquire()
        page: Page | None = None
        try:
            await self.start(headless=headless)
            assert self._context is not None
            page = await self._context.new_page()
            page.set_default_navigation_timeout(self.navigation_timeout_ms)
            page.set_default_timeout(self.action_timeout_ms)
            yield page
        finally:
            if page is not None:
                try:
                    await page.close()
                except Exception:
                    pass
            self._tab_semaphore.release()

    async def navigate(
        self,
        page: Page,
        url: str,
        wait_until: str = "domcontentloaded",
        retries: int = 1,
    ) -> NavigationResult:
        """Navigate to URL with bounded retries, SSRF validation, and access-issue detection."""
        from backend.utils.security import validate_public_http_url

        try:
            url = validate_public_http_url(url)
        except ValueError as exc:
            return NavigationResult(ok=False, url=url, final_url="", error=f"SSRF blocked: {exc}")

        last_error: str | None = None
        for attempt in range(retries + 1):
            try:
                response = await page.goto(
                    url,
                    wait_until=wait_until,  # type: ignore[arg-type]
                    timeout=self.navigation_timeout_ms,
                )
                if page.url and page.url.startswith(("http://", "https://")):
                    validate_public_http_url(page.url)
                status_code = response.status if response else None
                title = await page.title()
                issue = await self.detect_access_issues(page, status_code=status_code)
                ok = not issue.captcha_detected and not issue.restricted_access and (
                    status_code is None or status_code < 400
                )
                return NavigationResult(
                    ok=ok,
                    url=url,
                    final_url=page.url,
                    status_code=status_code,
                    title=title,
                    access_issue=issue,
                    error=issue.reason if not ok else None,
                )
            except PlaywrightTimeoutError:
                last_error = f"Navigation timed out after {self.navigation_timeout_ms}ms"
                logger.warning("Attempt %d/%d timeout for %s", attempt + 1, retries + 1, url)
            except Exception as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                logger.warning("Attempt %d/%d failed for %s: %s", attempt + 1, retries + 1, url, last_error)

        return NavigationResult(ok=False, url=url, final_url=page.url, error=last_error)

    async def detect_access_issues(self, page: Page, status_code: int | None = None) -> AccessIssue:
        """Detect login walls, CAPTCHAs, or access restrictions without bypassing them."""
        current_url = page.url.lower()
        try:
            html_snippet = (await page.content())[:12000].lower()
        except Exception:
            html_snippet = ""

        for marker in _CAPTCHA_MARKERS:
            if marker in html_snippet or marker in current_url:
                return AccessIssue(
                    captcha_detected=True,
                    reason=f"CAPTCHA or anti-bot verification detected ({marker}). Manual intervention required.",
                )

        if status_code in (401, 403, 429) or any(m in html_snippet for m in _RESTRICTED_MARKERS):
            return AccessIssue(
                restricted_access=True,
                reason=f"Restricted access or rate limit detected (status={status_code}).",
            )

        for marker in _LOGIN_MARKERS:
            if marker in current_url or (marker in html_snippet and "password" in html_snippet):
                return AccessIssue(
                    login_required=True,
                    reason=f"Authentication required ({marker}). Please sign in via /api/browser/setup.",
                )

        return AccessIssue()

    async def search_using_field(
        self,
        page: Page,
        selector: str,
        query: str,
        submit: bool = True,
    ) -> None:
        """Locate a search input by selector, fill query, and optionally press Enter."""
        locator = page.locator(selector).first
        await locator.wait_for(state="visible", timeout=self.action_timeout_ms)
        await locator.fill(query, timeout=self.action_timeout_ms)
        if submit:
            await locator.press("Enter", timeout=self.action_timeout_ms)
            await page.wait_for_load_state("domcontentloaded", timeout=self.navigation_timeout_ms)

    async def click(self, page: Page, selector: str) -> None:
        """Click an element matching selector."""
        locator = page.locator(selector).first
        await locator.wait_for(state="visible", timeout=self.action_timeout_ms)
        await locator.click(timeout=self.action_timeout_ms)

    async def fill_form(self, page: Page, fields: dict[str, str]) -> None:
        """Fill multiple form fields keyed by CSS/accessibility selector."""
        for selector, value in fields.items():
            locator = page.locator(selector).first
            await locator.wait_for(state="visible", timeout=self.action_timeout_ms)
            await locator.fill(value, timeout=self.action_timeout_ms)

    async def select_option(self, page: Page, selector: str, value: str) -> list[str]:
        """Select an option from a dropdown element."""
        locator = page.locator(selector).first
        await locator.wait_for(state="visible", timeout=self.action_timeout_ms)
        return await locator.select_option(value, timeout=self.action_timeout_ms)

    async def scroll(self, page: Page, direction: str = "down", amount: int = 800) -> None:
        """Scroll the page vertically."""
        delta = abs(amount) if direction.lower() == "down" else -abs(amount)
        await page.evaluate(f"window.scrollBy(0, {delta})")
        await page.wait_for_timeout(300)

    async def paginate_next(self, page: Page, next_selector: str) -> bool:
        """Click a pagination 'next' control if visible and enabled."""
        locator = page.locator(next_selector).first
        if await locator.count() == 0:
            return False
        if not await locator.is_visible() or not await locator.is_enabled():
            return False
        await locator.click(timeout=self.action_timeout_ms)
        await page.wait_for_load_state("domcontentloaded", timeout=self.navigation_timeout_ms)
        return True

    async def extract_visible_text(self, page: Page, max_chars: int | None = None) -> tuple[str, list[str]]:
        """Extract sanitized visible text from the current page DOM."""
        settings = get_settings()
        limit = max_chars or settings.max_page_text_chars
        html = await page.content()
        soup = BeautifulSoup(html, "lxml")
        for tag in soup(["script", "style", "noscript", "svg", "template"]):
            tag.decompose()
        raw_text = soup.get_text(separator="\n", strip=True)
        return sanitize_untrusted_text(raw_text, max_chars=limit)

    async def extract_links(self, page: Page, limit: int = 50) -> list[dict[str, str]]:
        """Extract deduplicated links and anchor text from the current page."""
        html = await page.content()
        base_url = page.url
        soup = BeautifulSoup(html, "lxml")
        links: list[dict[str, str]] = []
        seen: set[str] = set()
        for a in soup.find_all("a", href=True):
            href = a["href"].strip()
            if not href or href.startswith(("#", "javascript:", "mailto:")):
                continue
            full_url = urljoin(base_url, href)
            if full_url in seen:
                continue
            seen.add(full_url)
            text = " ".join(a.get_text(strip=True).split())
            links.append({"text": text[:200], "href": full_url})
            if len(links) >= limit:
                break
        return links

    async def extract_metadata(self, page: Page) -> dict[str, str]:
        """Extract page title, canonical URL, and standard meta tags."""
        html = await page.content()
        soup = BeautifulSoup(html, "lxml")
        meta: dict[str, str] = {
            "url": page.url,
            "title": (await page.title()).strip(),
        }
        canonical = soup.find("link", rel="canonical")
        if canonical and canonical.get("href"):
            meta["canonical_url"] = str(canonical["href"]).strip()
        for tag in soup.find_all("meta"):
            key = tag.get("name") or tag.get("property")
            content = tag.get("content")
            if key and content:
                meta[str(key).strip().lower()] = str(content).strip()[:500]
        return meta

    async def download_document(self, page: Page, url: str, filename: str | None = None) -> Path:
        """Download a permitted public document into the isolated download directory."""
        self.download_dir.mkdir(parents=True, exist_ok=True)
        async with page.expect_download(timeout=self.navigation_timeout_ms) as download_info:
            await page.goto(url, wait_until="commit", timeout=self.navigation_timeout_ms)
        download = await download_info.value
        target_name = filename or download.suggested_filename or "document.bin"
        safe_name = Path(target_name).name
        dest = self.download_dir / safe_name
        await download.save_as(str(dest))
        return dest

    async def take_screenshot(self, page: Page, filename: str = "capture.png") -> Path:
        """Take a screenshot only when needed, saved under browser_data/screenshots."""
        screenshots_dir = self.profile_dir.parent / "screenshots"
        screenshots_dir.mkdir(parents=True, exist_ok=True)
        dest = screenshots_dir / Path(filename).name
        await page.screenshot(path=str(dest), full_page=False)
        return dest

    def get_profile_status(self) -> dict[str, Any]:
        """Return local browser profile metadata without exposing cookies or secrets."""
        exists = self.profile_dir.exists()
        has_state = exists and any(self.profile_dir.iterdir())
        return {
            "profile_initialized": has_state,
            "profile_dir": str(self.profile_dir),
            "browser_running": self.is_running,
            "setup_mode_active": self.is_setup_mode,
            "headless_default": self.headless,
            "max_concurrent_tabs": self.max_concurrent_tabs,
        }


_browser_manager: BrowserManager | None = None


def get_browser_manager() -> BrowserManager:
    """Return singleton BrowserManager instance."""
    global _browser_manager
    if _browser_manager is None:
        _browser_manager = BrowserManager()
    return _browser_manager
