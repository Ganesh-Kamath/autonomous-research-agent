"""Google Search source adapter."""

from typing import Any
from urllib.parse import parse_qs, quote_plus, urlparse

import httpx
from bs4 import BeautifulSoup

from backend.browser.manager import BrowserManager
from backend.sources.base import BaseSourceAdapter, SourceSearchItem, SourceSearchResult


def parse_google_html(html: str, limit: int = 10) -> list[SourceSearchItem]:
    """Extract clean search results from Google Search HTML, filtering ads and Google redirects."""
    soup = BeautifulSoup(html, "lxml")
    items: list[SourceSearchItem] = []
    seen: set[str] = set()
    for h3 in soup.find_all("h3"):
        parent_a = h3.find_parent("a", href=True)
        if not parent_a:
            continue
        href = str(parent_a["href"]).strip()
        if href.startswith("/url?"):
            qs = parse_qs(urlparse(href).query)
            href = (qs.get("q") or [""])[0]
        if not href.startswith("http"):
            continue
        host = (urlparse(href).hostname or "").lower()
        if any(skip in host for skip in ("google.com", "googleadservices.com", "gstatic.com", "googleusercontent.com")):
            continue
        if href in seen:
            continue
        seen.add(href)
        title = " ".join(h3.get_text(" ", strip=True).split())
        if not title:
            continue

        snippet = ""
        block = h3.find_parent("div", class_="g") or h3.find_parent("div")
        if block:
            # Prefer known snippet containers, fallback to block text minus title
            snip_el = block.select_one("div.VwiC3b, span.aCOpRe, div[data-sncf]")
            if snip_el:
                snippet = " ".join(snip_el.get_text(" ", strip=True).split())
            elif block.parent:
                full = " ".join(block.parent.get_text(" ", strip=True).split())
                snippet = full.replace(title, "", 1).strip()

        items.append(
            SourceSearchItem(
                title=title[:220],
                url=href,
                snippet=snippet[:350],
                source_key="google",
            )
        )
        if len(items) >= limit:
            break
    return items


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

    async def _fallback_duckduckgo(self, query: str, limit: int = 10) -> SourceSearchResult | None:
        """Permitted HTML fallback when Google Search is blocked by consent or CAPTCHA."""
        try:
            async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
                resp = await client.get(
                    "https://html.duckduckgo.com/html/",
                    params={"q": query},
                    headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"},
                )
                if resp.status_code != 200:
                    return None
                soup = BeautifulSoup(resp.text, "lxml")
                items: list[SourceSearchItem] = []
                for res in soup.select("div.result"):
                    a = res.select_one("a.result__a")
                    if not a or not a.get("href"):
                        continue
                    href = str(a["href"])
                    if "uddg=" in href:
                        href = (parse_qs(urlparse(href).query).get("uddg") or [href])[0]
                    if not href.startswith("http"):
                        continue
                    title = " ".join(a.get_text(" ", strip=True).split())
                    snip_el = res.select_one("a.result__snippet, div.result__snippet")
                    snippet = " ".join(snip_el.get_text(" ", strip=True).split()) if snip_el else ""
                    items.append(
                        SourceSearchItem(
                            title=title[:220],
                            url=href,
                            snippet=snippet[:350],
                            source_key=self.key,
                            metadata={"fallback_engine": "duckduckgo"},
                        )
                    )
                    if len(items) >= limit:
                        break
                if items:
                    return SourceSearchResult(
                        ok=True,
                        source_key=self.key,
                        query=query,
                        items=items,
                        access_status="fallback_accessible",
                    )
        except Exception:
            return None
        return None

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
            if not nav.ok or "consent.google" in (nav.final_url or "").lower():
                fallback = await self._fallback_duckduckgo(query, limit=limit)
                if fallback is not None:
                    return fallback
                return SourceSearchResult(
                    ok=False,
                    source_key=self.key,
                    query=query,
                    access_status=status,
                    error=detail or "Google Search blocked by consent or CAPTCHA.",
                )

            try:
                await page.wait_for_selector("div#search, div#rso", timeout=5000)
            except Exception:
                pass

            html = await page.content()
            items = parse_google_html(html, limit=limit)
            if not items:
                fallback = await self._fallback_duckduckgo(query, limit=limit)
                if fallback is not None:
                    return fallback

            return SourceSearchResult(
                ok=True,
                source_key=self.key,
                query=query,
                items=items,
                access_status=status,
            )
