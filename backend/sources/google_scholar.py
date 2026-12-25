"""Google Scholar source adapter for academic papers."""

from typing import Any
from urllib.parse import quote_plus

from bs4 import BeautifulSoup

from backend.browser.manager import BrowserManager
from backend.sources.base import BaseSourceAdapter, SourceSearchItem, SourceSearchResult


def parse_google_scholar_html(html: str, fallback_url: str, limit: int = 10) -> list[SourceSearchItem]:
    """Extract academic paper titles, authors/venues, snippets, and URLs from Google Scholar HTML."""
    soup = BeautifulSoup(html, "lxml")
    items: list[SourceSearchItem] = []
    for block in soup.select("div.gs_ri"):
        h3 = block.select_one("h3.gs_rt")
        if not h3:
            continue
        a = h3.find("a", href=True)
        title = " ".join(h3.get_text(" ", strip=True).split())
        href = str(a["href"]) if a else fallback_url
        meta_el = block.select_one("div.gs_a")
        snippet_el = block.select_one("div.gs_rs")
        items.append(
            SourceSearchItem(
                title=title[:260],
                url=href,
                snippet=" ".join(snippet_el.get_text(" ", strip=True).split())[:350] if snippet_el else "",
                source_key="google_scholar",
                metadata={
                    "authors_venue": " ".join(meta_el.get_text(" ", strip=True).split()) if meta_el else ""
                },
            )
        )
        if len(items) >= limit:
            break
    return items


class GoogleScholarAdapter(BaseSourceAdapter):
    key = "google_scholar"
    name = "Google Scholar"
    base_url = "https://scholar.google.com"
    check_url = "https://scholar.google.com"
    requires_auth = False
    rate_limit_seconds = 2.0
    supports_official_api = False

    def build_search_url(self, query: str, **kwargs: Any) -> str:
        year_from = kwargs.get("year_from")
        url = f"{self.base_url}/scholar?q={quote_plus(query)}"
        if year_from:
            url += f"&as_ylo={int(year_from)}"
        return url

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
                # Primary open-access fallback via arXiv API when Scholar is CAPTCHA'd/blocked
                arxiv_res = await self.search_arxiv(query, limit=min(limit, 10))
                if arxiv_res.ok and arxiv_res.items:
                    return arxiv_res
                return SourceSearchResult(
                    ok=False,
                    source_key=self.key,
                    query=query,
                    access_status=status,
                    error=detail,
                )

            html = await page.content()
            items = parse_google_scholar_html(html, fallback_url=url, limit=limit)
            if not items:
                arxiv_res = await self.search_arxiv(query, limit=min(limit, 10))
                if arxiv_res.ok and arxiv_res.items:
                    return arxiv_res

            return SourceSearchResult(
                ok=True,
                source_key=self.key,
                query=query,
                items=items,
                access_status=status,
            )

    async def search_arxiv(self, query: str, limit: int = 6) -> SourceSearchResult:
        """Query arXiv's official public Atom API for open-access academic preprints."""
        import xml.etree.ElementTree as ET
        import httpx

        await self._respect_rate_limit()
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(
                    "https://export.arxiv.org/api/query",
                    params={"search_query": f"all:{query}", "start": 0, "max_results": min(limit, 15)},
                )
                resp.raise_for_status()
            root = ET.fromstring(resp.text)
            ns = {"atom": "http://www.w3.org/2005/Atom"}
            items: list[SourceSearchItem] = []
            for entry in root.findall("atom:entry", ns)[:limit]:
                title = " ".join((entry.findtext("atom:title", default="", namespaces=ns)).split())
                summary = " ".join((entry.findtext("atom:summary", default="", namespaces=ns)).split())[:450]
                link_url = entry.findtext("atom:id", default="", namespaces=ns).strip()
                published = entry.findtext("atom:published", default="", namespaces=ns).strip()
                authors = [
                    a.findtext("atom:name", default="", namespaces=ns).strip()
                    for a in entry.findall("atom:author", ns)[:5]
                ]
                items.append(
                    SourceSearchItem(
                        title=title,
                        url=link_url,
                        snippet=summary,
                        source_key="arxiv",
                        metadata={"authors": authors, "published": published, "open_access": True},
                    )
                )
            return SourceSearchResult(
                ok=True,
                source_key="arxiv",
                query=query,
                items=items,
                access_status="accessible",
            )
        except Exception as exc:
            return SourceSearchResult(
                ok=False,
                source_key="arxiv",
                query=query,
                access_status="error",
                error=f"{type(exc).__name__}: {exc}",
            )
