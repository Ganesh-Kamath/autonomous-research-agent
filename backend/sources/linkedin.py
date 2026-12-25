"""LinkedIn source adapter (requires manual authentication in isolated browser profile)."""

from typing import Any
from urllib.parse import quote_plus

from bs4 import BeautifulSoup

from backend.browser.manager import BrowserManager
from backend.sources.base import BaseSourceAdapter, SourceSearchItem, SourceSearchResult


def parse_linkedin_html(html: str, limit: int = 10) -> list[SourceSearchItem]:
    """Extract visible LinkedIn search results when authenticated."""
    soup = BeautifulSoup(html, "lxml")
    items: list[SourceSearchItem] = []
    seen: set[str] = set()
    for a in soup.find_all("a", href=True):
        href = str(a["href"])
        if not any(seg in href for seg in ("/in/", "/company/", "/posts/", "/pulse/")):
            continue
        full_url = href.split("?")[0]
        if not full_url.startswith("http"):
            full_url = f"https://www.linkedin.com{full_url}"
        if full_url in seen:
            continue
        title = " ".join(a.get_text(" ", strip=True).split())
        if not title:
            continue
        seen.add(full_url)
        container = a.find_parent("li") or a.find_parent("div")
        snippet = ""
        if container:
            full_txt = " ".join(container.get_text(" ", strip=True).split())
            snippet = full_txt.replace(title, "", 1).strip()[:300]
        items.append(
            SourceSearchItem(
                title=title[:220],
                url=full_url,
                snippet=snippet,
                source_key="linkedin",
            )
        )
        if len(items) >= limit:
            break
    return items


class LinkedInAdapter(BaseSourceAdapter):
    key = "linkedin"
    name = "LinkedIn"
    base_url = "https://www.linkedin.com"
    check_url = "https://www.linkedin.com/feed/"
    requires_auth = True
    rate_limit_seconds = 2.5
    supports_official_api = False

    def build_search_url(self, query: str, **kwargs: Any) -> str:
        category = kwargs.get("category", "content")
        return f"{self.base_url}/search/results/{quote_plus(str(category))}/?keywords={quote_plus(query)}"

    async def _detect_authenticated_session(self, page: Any) -> bool:
        url = page.url.lower()
        if any(m in url for m in ("/login", "/authwall", "/uas/login", "/signup", "/checkpoint/")):
            return False
        try:
            html = (await page.content())[:15000].lower()
            return "global-nav" in html or "/feed" in url
        except Exception:
            return False

    async def search(
        self,
        query: str,
        browser: BrowserManager,
        limit: int = 10,
        **kwargs: Any,
    ) -> SourceSearchResult:
        await self._respect_rate_limit()
        url = self.build_search_url(query, **kwargs)
        async with browser.acquire_page() as page:
            nav = await browser.navigate(page, url)
            status, _, detail = self._classify_navigation_issue(nav)
            if not nav.ok or status in ("login_required", "captcha_detected", "restricted"):
                return SourceSearchResult(
                    ok=False,
                    source_key=self.key,
                    query=query,
                    access_status=status,
                    error=detail,
                )

            try:
                await page.wait_for_selector("main, .search-results-container", timeout=5000)
            except Exception:
                pass

            html = await page.content()
            items = parse_linkedin_html(html, limit=limit)
            return SourceSearchResult(
                ok=True,
                source_key=self.key,
                query=query,
                items=items,
                access_status=status,
            )
