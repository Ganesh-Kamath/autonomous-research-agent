"""Reddit source adapter."""

from typing import Any
from urllib.parse import quote_plus

import httpx
from bs4 import BeautifulSoup

from backend.browser.manager import BrowserManager
from backend.sources.base import BaseSourceAdapter, SourceSearchItem, SourceSearchResult


def parse_reddit_json(payload: dict[str, Any], limit: int = 10) -> list[SourceSearchItem]:
    """Parse Reddit's public search.json response into SourceSearchItems."""
    children = ((payload.get("data") or {}).get("children")) or []
    items: list[SourceSearchItem] = []
    for child in children:
        post = child.get("data") or {}
        title = " ".join(str(post.get("title") or "").split())
        permalink = str(post.get("permalink") or "")
        if not title or not permalink:
            continue
        full_url = f"https://www.reddit.com{permalink}" if permalink.startswith("/") else permalink
        selftext = " ".join(str(post.get("selftext") or "").split())[:300]
        subreddit = str(post.get("subreddit_name_prefixed") or post.get("subreddit") or "")
        score = post.get("score")
        snippet = selftext or f"{subreddit} (score={score})"
        items.append(
            SourceSearchItem(
                title=title[:220],
                url=full_url,
                snippet=snippet[:350],
                source_key="reddit",
                metadata={
                    "subreddit": subreddit,
                    "score": score,
                    "num_comments": post.get("num_comments"),
                },
            )
        )
        if len(items) >= limit:
            break
    return items


def parse_old_reddit_html(html: str, limit: int = 10) -> list[SourceSearchItem]:
    """Parse Old Reddit or standard Reddit HTML into SourceSearchItems."""
    soup = BeautifulSoup(html, "lxml")
    items: list[SourceSearchItem] = []
    seen: set[str] = set()

    # Old Reddit search results
    for res in soup.select("div.search-result"):
        a = res.select_one("a.search-title")
        if not a or not a.get("href"):
            continue
        href = str(a["href"])
        full_url = href if href.startswith("http") else f"https://www.reddit.com{href}"
        if full_url in seen:
            continue
        seen.add(full_url)
        title = " ".join(a.get_text(" ", strip=True).split())
        snip_el = res.select_one("div.search-result-body")
        sub_el = res.select_one("a.search-subreddit-link")
        score_el = res.select_one("span.search-score")
        snippet = " ".join(snip_el.get_text(" ", strip=True).split())[:300] if snip_el else ""
        items.append(
            SourceSearchItem(
                title=title[:220],
                url=full_url,
                snippet=snippet,
                source_key="reddit",
                metadata={
                    "subreddit": sub_el.get_text(strip=True) if sub_el else "",
                    "score": score_el.get_text(strip=True) if score_el else "",
                },
            )
        )
        if len(items) >= limit:
            return items

    # Generic fallback for /comments/ links
    for a in soup.find_all("a", href=True):
        href = str(a["href"])
        if "/comments/" not in href:
            continue
        full_url = href if href.startswith("http") else f"https://www.reddit.com{href}"
        if full_url in seen:
            continue
        title = " ".join(a.get_text(" ", strip=True).split())
        if not title:
            continue
        seen.add(full_url)
        items.append(
            SourceSearchItem(
                title=title[:220],
                url=full_url,
                snippet="",
                source_key="reddit",
            )
        )
        if len(items) >= limit:
            break
    return items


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
        return f"https://old.reddit.com/search?q={quote_plus(query)}&sort={quote_plus(str(sort))}"

    async def _detect_authenticated_session(self, page: Any) -> bool:
        try:
            html = (await page.content())[:15000].lower()
            return "user-drawer" in html or "create-post" in html or "logout" in html
        except Exception:
            return False

    async def _search_json(self, query: str, limit: int = 10, sort: str = "relevance") -> SourceSearchResult | None:
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(
                    f"{self.base_url}/search.json",
                    params={"q": query, "sort": sort, "limit": min(limit, 25)},
                    headers={"User-Agent": "AutonomousResearchAgent/0.2 (educational-research)"},
                )
                if resp.status_code != 200:
                    return None
                items = parse_reddit_json(resp.json(), limit=limit)
                return SourceSearchResult(
                    ok=True,
                    source_key=self.key,
                    query=query,
                    items=items,
                    access_status="accessible",
                )
        except Exception:
            return None

    async def search(
        self,
        query: str,
        browser: BrowserManager,
        limit: int = 10,
        **kwargs: Any,
    ) -> SourceSearchResult:
        await self._respect_rate_limit()
        sort = str(kwargs.get("sort", "relevance"))
        json_res = await self._search_json(query, limit=limit, sort=sort)
        if json_res is not None and json_res.items:
            return json_res

        url = self.build_search_url(query, sort=sort, **kwargs)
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
            items = parse_old_reddit_html(html, limit=limit)
            return SourceSearchResult(
                ok=True,
                source_key=self.key,
                query=query,
                items=items,
                access_status=status,
            )
