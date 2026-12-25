"""Google Search source adapter."""

from typing import Any
from urllib.parse import quote_plus

from bs4 import BeautifulSoup

from backend.browser.manager import BrowserManager
from backend.sources.base import BaseSourceAdapter, SourceSearchItem, SourceSearchResult


class GoogleAdapter(BaseSourceAdapter):
    key = "google"
    name = "Google Search"
    base_url = "https://www.google.com"
    check_url = "https://www.google.com"
    requires_auth = False
    rate_limit_seconds = 1.5
    supports_official_api = False

    def build_search_url(self, query: str, **kwargs: Any) -> str:
        num = min(int(kwargs.get("limit", 10)), 20)
        return f"{self.base_url}/search?q={quote_plus(query)}&num={num}"

    async def search(
        self,
        query: str,
        browser: BrowserManager,
        limit: int = 10,
        **kwargs: Any,
    ) -> SourceSearchResult:
        await self._respect_rate_limit()
        url = self.build_search_url(query, limit=limit, **kwargs)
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
            for h3 in soup.find_all("h3"):
                parent_a = h3.find_parent("a", href=True)
                if not parent_a:
                    continue
                href = str(parent_a["href"])
                if not href.startswith("http"):
                    continue
                title = " ".join(h3.get_text(strip=True).split())
                container = parent_a.find_parent("div")
                snippet = ""
                if container and container.parent:
                    snippet = " ".join(container.parent.get_text(" ", strip=True).split())[:300]
                items.append(
                    SourceSearchItem(
                        title=title,
                        url=href,
                        snippet=snippet,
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
