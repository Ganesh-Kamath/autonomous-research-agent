"""Kaggle source adapter for dataset and notebook discovery."""

from typing import Any
from urllib.parse import quote_plus

from bs4 import BeautifulSoup

from backend.browser.manager import BrowserManager
from backend.sources.base import BaseSourceAdapter, SourceSearchItem, SourceSearchResult


def parse_kaggle_html(html: str, limit: int = 10) -> list[SourceSearchItem]:
    """Extract Kaggle dataset titles, owners, URLs, and snippets from rendered HTML."""
    soup = BeautifulSoup(html, "lxml")
    items: list[SourceSearchItem] = []
    seen: set[str] = set()
    for a in soup.find_all("a", href=True):
        href = str(a["href"])
        if not href.startswith("/datasets/"):
            continue
        clean_path = href.split("?")[0]
        parts = [p for p in clean_path.strip("/").split("/") if p]
        if len(parts) < 3:
            continue
        full_url = f"https://www.kaggle.com{clean_path}"
        if full_url in seen:
            continue
        title = " ".join(a.get_text(" ", strip=True).split())
        if not title:
            continue
        seen.add(full_url)
        owner = parts[1]
        container = a.find_parent("li") or a.find_parent("div")
        snippet = ""
        if container:
            full_txt = " ".join(container.get_text(" ", strip=True).split())
            snippet = full_txt.replace(title, "", 1).strip()[:300]
        items.append(
            SourceSearchItem(
                title=title[:220],
                url=full_url,
                snippet=snippet or f"Kaggle dataset by {owner}",
                source_key="kaggle",
                metadata={"owner": owner, "slug": f"{owner}/{parts[2]}"},
            )
        )
        if len(items) >= limit:
            break
    return items


class KaggleAdapter(BaseSourceAdapter):
    key = "kaggle"
    name = "Kaggle"
    base_url = "https://www.kaggle.com"
    check_url = "https://www.kaggle.com/datasets"
    requires_auth = False
    rate_limit_seconds = 1.5
    supports_official_api = False

    def build_search_url(self, query: str, **kwargs: Any) -> str:
        section = kwargs.get("section", "datasets")
        return f"{self.base_url}/search?q={quote_plus(query)}+in%3A{quote_plus(str(section))}"

    async def _detect_authenticated_session(self, page: Any) -> bool:
        try:
            html = (await page.content())[:15000].lower()
            return "sign out" in html or "your work" in html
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

            try:
                await page.wait_for_selector("a[href^='/datasets/']", timeout=5000)
            except Exception:
                pass

            html = await page.content()
            items = parse_kaggle_html(html, limit=limit)
            return SourceSearchResult(
                ok=True,
                source_key=self.key,
                query=query,
                items=items,
                access_status=status,
            )
