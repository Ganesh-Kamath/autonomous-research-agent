"""Reddit source adapter."""

from typing import Any
from urllib.parse import quote_plus

from bs4 import BeautifulSoup

from backend.browser.manager import BrowserManager
from backend.sources.base import BaseSourceAdapter, SourceSearchItem, SourceSearchResult


class RedditAdapter(BaseSourceAdapter):
    key = "reddit"
    name = "Reddit"
    base_url = "https://www.reddit.com"
    check_url = "https://www.reddit.com"
    requires_auth = False
    rate_limit_seconds = 1.5
    supports_official_api = True

    def build_search_url(self, query: str, **kwargs: Any) -> str:
        sort = kwargs.get("sort", "relevance")
        return f"{self.base_url}/search/?q={quote_plus(query)}&sort={quote_plus(str(sort))}"

    async def _detect_authenticated_session(self, page: Any) -> bool:
        try:
            html = (await page.content())[:15000].lower()
            return "user-drawer" in html or "create-post" in html or "logout" in html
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
            if not nav.ok:
                return SourceSearchResult(
                    ok=False,
                    source_key=self.key,
                    query=query,
                    access_status=status,
                    error=detail,
                )

            html = await page.content()
            soup = BeautifulSoup(html, "lxml")
            items: list[SourceSearchItem] = []
            seen: set[str] = set()
            for a in soup.find_all("a", href=True):
                href = str(a["href"])
                if "/comments/" not in href:
                    continue
                full_url = href if href.startswith("http") else f"{self.base_url}{href}"
                if full_url in seen:
                    continue
                seen.add(full_url)
                title = " ".join(a.get_text(" ", strip=True).split())
                if not title:
                    continue
                items.append(
                    SourceSearchItem(
                        title=title[:220],
                        url=full_url,
                        snippet="",
                        source_key=self.key,
                    )
                )
                if len(items) >= limit:
                    break

            return SourceSearchResult(
                ok=True,
                source_key=self.key,
                query=query,
                items=items,
                access_status=status,
            )
