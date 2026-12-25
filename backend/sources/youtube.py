"""YouTube source adapter."""

from typing import Any
from urllib.parse import quote_plus

from bs4 import BeautifulSoup

from backend.browser.manager import BrowserManager
from backend.sources.base import BaseSourceAdapter, SourceSearchItem, SourceSearchResult


class YouTubeAdapter(BaseSourceAdapter):
    key = "youtube"
    name = "YouTube"
    base_url = "https://www.youtube.com"
    check_url = "https://www.youtube.com"
    requires_auth = False
    rate_limit_seconds = 1.5
    supports_official_api = True

    def build_search_url(self, query: str, **kwargs: Any) -> str:
        return f"{self.base_url}/results?search_query={quote_plus(query)}"

    async def _detect_authenticated_session(self, page: Any) -> bool:
        try:
            html = (await page.content())[:15000].lower()
            return "avatar-btn" in html or "sign out" in html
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
                if not href.startswith("/watch?v="):
                    continue
                full_url = f"{self.base_url}{href.split('&')[0]}"
                if full_url in seen:
                    continue
                title = (a.get("title") or a.get_text(" ", strip=True)).strip()
                if not title:
                    continue
                seen.add(full_url)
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

    async def inspect_video(self, video_url: str, browser: BrowserManager) -> dict[str, Any]:
        """Extract title and metadata for a YouTube video page."""
        await self._respect_rate_limit()
        async with browser.acquire_page() as page:
            nav = await browser.navigate(page, video_url)
            if not nav.ok:
                return {"ok": False, "url": video_url, "error": nav.error}
            meta = await browser.extract_metadata(page)
            return {
                "ok": True,
                "url": nav.final_url,
                "title": meta.get("title", ""),
                "description": meta.get("description", ""),
                "keywords": meta.get("keywords", ""),
                "transcript_available": False,
                "observation_scope": "metadata_only",
            }
