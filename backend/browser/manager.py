"""Reusable Playwright Chromium browser manager with persistent isolated profile."""

import asyncio
import logging
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

from bs4 import BeautifulSoup
from playwright.async_api import (
    BrowserContext,
    Error as PlaywrightError,
    Page,
    Playwright,
    TimeoutError as PlaywrightTimeoutError,
    async_playwright,
)

from backend.config import get_settings
from backend.utils.security import sanitize_untrusted_text

logger = logging.getLogger(__name__)

SOURCE_LOGIN_URLS: dict[str, str] = {
    "google": "https://accounts.google.com/",
    "youtube": "https://accounts.google.com/ServiceLogin?service=youtube",
    "reddit": "https://www.reddit.com/login/",
    "github": "https://github.com/login",
    "linkedin": "https://www.linkedin.com/login",
    "google_scholar": "https://scholar.google.com/",
    "kaggle": "https://www.kaggle.com/account/login",
}

_BLOCKED_ANALYTICS_HOSTS = (
    "google-analytics.com",
    "googletagmanager.com",
    "doubleclick.net",
    "analytics.twitter.com",
    "connect.facebook.net",
)

_CAPTCHA_VISIBLE_MARKERS = (
    "verify you are human",
    "i am not a robot",
    "unusual traffic from your computer",
    "detected unusual traffic",
    "are you a robot",
    "complete the security check",
)

_CAPTCHA_URL_MARKERS = (
    "/sorry/",
    "recaptcha",
    "hcaptcha",
    "cf-turnstile",
    "challenges.cloudflare.com",
)

_LOGIN_MARKERS = (
    "/login",
    "/signin",
    "/sign-in",
    "/authwall",
    "/uas/login",
    "/checkpoint/",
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
        self._last_used_monotonic: float = time.monotonic()

    @property
    def is_running(self) -> bool:
        return self._context is not None

    @property
    def is_setup_mode(self) -> bool:
        return self._setup_mode_active and self.is_running

    def _on_context_closed(self) -> None:
        """Handle manual browser closure or Chromium crash cleanly."""
        logger.info("Browser context closed.")
        self._context = None
        self._setup_mode_active = False

    async def _route_filter(self, route: Any) -> None:
        """Block heavy/unnecessary media, images, fonts, and analytics in headless mode."""
        try:
            req = route.request
            if req.resource_type in ("image", "media", "font"):
                await route.abort()
                return
            url_lower = req.url.lower()
            if any(host in url_lower for host in _BLOCKED_ANALYTICS_HOSTS):
                await route.abort()
                return
            await route.continue_()
        except Exception:
            try:
                await route.continue_()
            except Exception:
                pass

    async def start(self, headless: bool | None = None) -> None:
        """Start the persistent Chromium browser context if not already running."""
        async with self._lock:
            target_headless = self.headless if headless is None else headless
            if self._context is not None:
                # Never allow headless background research to close an active setup window
                if self._setup_mode_active and target_headless:
                    raise RuntimeError(
                        "Browser setup window is currently open for manual login. "
                        "Close the setup browser before running headless research."
                    )
                if self._setup_mode_active != (not target_headless):
                    await self._stop_unlocked()
                else:
                    return

            self.profile_dir.mkdir(parents=True, exist_ok=True)
            self.download_dir.mkdir(parents=True, exist_ok=True)

            if self._playwright is None:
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
            self._context.on("close", lambda _ctx=None: self._on_context_closed())
            self._context.set_default_navigation_timeout(self.navigation_timeout_ms)
            self._context.set_default_timeout(self.action_timeout_ms)
            if target_headless:
                await self._context.route("**/*", self._route_filter)
            self._setup_mode_active = not target_headless
            self._last_used_monotonic = time.monotonic()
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

    async def stop_if_idle(self, max_idle_seconds: int = 300) -> bool:
        """Shut down headless browser context after prolonged inactivity to save RAM."""
        async with self._lock:
            if (
                self._context is not None
                and not self._setup_mode_active
                and (time.monotonic() - self._last_used_monotonic) >= max_idle_seconds
            ):
                logger.info("Stopping idle headless browser after %ds of inactivity.", max_idle_seconds)
                await self._stop_unlocked()
                return True
        return False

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

    async def launch_setup_session(
        self,
        urls: list[str] | None = None,
        source_key: str | None = None,
    ) -> dict[str, Any]:
        """
        Launch a visible (headed) Chromium window using the isolated profile
        so the user can manually sign in to authorised research sources.
        """
        await self.start(headless=False)
        assert self._context is not None

        opened_urls: list[str] = []
        if source_key and source_key in SOURCE_LOGIN_URLS:
            target_urls = [SOURCE_LOGIN_URLS[source_key]]
        else:
            target_urls = urls or [
                SOURCE_LOGIN_URLS["google"],
                SOURCE_LOGIN_URLS["github"],
                SOURCE_LOGIN_URLS["reddit"],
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
        """Acquire a bounded tab (semaphore-controlled), recovering once from TargetClosedError."""
        await self._tab_semaphore.acquire()
        page: Page | None = None
        try:
            try:
                await self.start(headless=headless)
                assert self._context is not None
                page = await self._context.new_page()
            except PlaywrightError as exc:
                if "closed" in str(exc).lower():
                    logger.warning("Browser context closed unexpectedly; restarting once.")
                    await self.stop()
                    await self.start(headless=headless)
                    assert self._context is not None
                    page = await self._context.new_page()
                else:
                    raise

            page.set_default_navigation_timeout(self.navigation_timeout_ms)
            page.set_default_timeout(self.action_timeout_ms)
            self._last_used_monotonic = time.monotonic()
            yield page
        finally:
            self._last_used_monotonic = time.monotonic()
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
        """Detect login walls, CAPTCHAs, or access restrictions using visible text, URL, and title."""
        current_url = (getattr(page, "url", "") or "").lower()
        title_text = ""
        try:
            raw_title = await page.title()
            if isinstance(raw_title, str):
                title_text = raw_title.lower()
        except Exception:
            pass

        visible_text = ""
        try:
            raw_inner = await page.inner_text("body")
            if isinstance(raw_inner, str):
                visible_text = raw_inner[:10000].lower()
        except Exception:
            pass

        html_snippet = ""
        try:
            raw_html = await page.content()
            if isinstance(raw_html, str):
                html_snippet = raw_html[:12000].lower()
                if not visible_text:
                    soup = BeautifulSoup(html_snippet, "lxml")
                    for tag in soup(["script", "style", "noscript"]):
                        tag.decompose()
                    visible_text = soup.get_text(" ", strip=True).lower()
        except Exception:
            pass

        for marker in _CAPTCHA_URL_MARKERS:
            if marker in current_url or marker in title_text:
                return AccessIssue(
                    captcha_detected=True,
                    reason=f"CAPTCHA or anti-bot verification detected ({marker}). Manual intervention required.",
                )

        for marker in _CAPTCHA_VISIBLE_MARKERS:
            if marker in visible_text or marker in title_text:
                return AccessIssue(
                    captcha_detected=True,
                    reason=f"CAPTCHA or anti-bot verification detected ({marker}). Manual intervention required.",
                )

        if status_code in (401, 403, 429) or any(m in visible_text or m in title_text for m in _RESTRICTED_MARKERS):
            return AccessIssue(
                restricted_access=True,
                reason=f"Restricted access or rate limit detected (status={status_code}).",
            )

        for marker in _LOGIN_MARKERS:
            if marker in current_url or (marker in visible_text and "password" in html_snippet):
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
