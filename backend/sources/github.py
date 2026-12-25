"""GitHub source adapter with official public REST API & browser support."""

from typing import Any
from urllib.parse import quote_plus

import httpx
from bs4 import BeautifulSoup

from backend.browser.manager import BrowserManager
from backend.sources.base import BaseSourceAdapter, SourceSearchItem, SourceSearchResult


class GitHubAdapter(BaseSourceAdapter):
    key = "github"
    name = "GitHub"
    base_url = "https://github.com"
    check_url = "https://github.com"
    requires_auth = False
    rate_limit_seconds = 1.0
    supports_official_api = True

    def build_search_url(self, query: str, **kwargs: Any) -> str:
        search_type = kwargs.get("search_type", "repositories")
        return f"{self.base_url}/search?q={quote_plus(query)}&type={quote_plus(str(search_type))}"

    async def _detect_authenticated_session(self, page: Any) -> bool:
        try:
            meta = await page.locator('meta[name="user-login"]').get_attribute("content")
            return bool(meta and meta.strip())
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
        # Prefer official public GitHub Search API when unauthenticated/public
        if kwargs.get("use_api", True):
            api_result = await self._search_via_api(query, limit=limit)
            if api_result is not None:
                return api_result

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
                parts = [p for p in href.strip("/").split("/") if p]
                if len(parts) == 2 and href.startswith("/") and not any(
                    parts[0] in ("features", "topics", "collections", "sponsors", "settings", "login", "signup")
                    for _ in [0]
                ):
                    full_url = f"{self.base_url}/{parts[0]}/{parts[1]}"
                    if full_url in seen:
                        continue
                    seen.add(full_url)
                    title = " ".join(a.get_text(" ", strip=True).split()) or f"{parts[0]}/{parts[1]}"
                    items.append(
                        SourceSearchItem(
                            title=title,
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

    def _api_headers(self, accept: str = "application/vnd.github+json") -> dict[str, str]:
        from backend.config import get_settings

        headers = {
            "Accept": accept,
            "User-Agent": "AutonomousResearchAgent/0.2",
        }
        token = get_settings().github_token.strip()
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    async def _search_via_api(self, query: str, limit: int = 10) -> SourceSearchResult | None:
        """Query GitHub's official public repository search API."""
        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                resp = await client.get(
                    "https://api.github.com/search/repositories",
                    params={"q": query, "per_page": min(limit, 20)},
                    headers=self._api_headers(),
                )
                if resp.status_code == 403 and resp.headers.get("X-RateLimit-Remaining") == "0":
                    return SourceSearchResult(
                        ok=False,
                        source_key=self.key,
                        query=query,
                        access_status="rate_limited",
                        error="GitHub API rate limit exceeded; configure GITHUB_TOKEN for higher limits.",
                    )
                if resp.status_code != 200:
                    return None
                data = resp.json()
                items = [
                    SourceSearchItem(
                        title=repo.get("full_name", ""),
                        url=repo.get("html_url", ""),
                        snippet=(repo.get("description") or "")[:300],
                        source_key=self.key,
                        metadata={
                            "stars": repo.get("stargazers_count", 0),
                            "language": repo.get("language"),
                            "forks": repo.get("forks_count", 0),
                            "updated_at": repo.get("updated_at"),
                        },
                    )
                    for repo in data.get("items", [])[:limit]
                ]
                return SourceSearchResult(
                    ok=True,
                    source_key=self.key,
                    query=query,
                    items=items,
                    access_status="accessible",
                )
        except Exception:
            return None

    async def investigate_repository(self, owner_repo: str) -> dict[str, Any]:
        """Fetch repository metadata and README summary via official GitHub API."""
        clean = owner_repo.strip().strip("/")
        if clean.startswith("https://github.com/"):
            clean = clean.removeprefix("https://github.com/").strip("/")
        parts = clean.split("/")
        if len(parts) < 2:
            return {"ok": False, "error": "Expected 'owner/repo' or GitHub repository URL."}
        slug = f"{parts[0]}/{parts[1]}"
        async with httpx.AsyncClient(timeout=15.0) as client:
            repo_resp = await client.get(
                f"https://api.github.com/repos/{slug}",
                headers=self._api_headers(),
            )
            if repo_resp.status_code != 200:
                return {"ok": False, "status_code": repo_resp.status_code, "error": "Failed to fetch repository"}
            repo = repo_resp.json()
            return {
                "ok": True,
                "full_name": repo.get("full_name"),
                "url": repo.get("html_url"),
                "description": repo.get("description"),
                "stars": repo.get("stargazers_count"),
                "forks": repo.get("forks_count"),
                "open_issues": repo.get("open_issues_count"),
                "language": repo.get("language"),
                "license": (repo.get("license") or {}).get("spdx_id"),
                "topics": repo.get("topics", []),
                "default_branch": repo.get("default_branch"),
                "updated_at": repo.get("updated_at"),
            }

    async def investigate_repository_deep(self, owner_repo: str) -> dict[str, Any]:
        """Inspect repository metadata, root structure, README excerpt, and latest release in parallel."""
        import asyncio

        base_info = await self.investigate_repository(owner_repo)
        if not base_info.get("ok"):
            return base_info

        slug = base_info["full_name"]
        async with httpx.AsyncClient(timeout=15.0) as client:
            headers = self._api_headers()
            raw_headers = self._api_headers("application/vnd.github.raw+json")
            contents_resp, readme_resp, releases_resp = await asyncio.gather(
                client.get(f"https://api.github.com/repos/{slug}/contents", headers=headers),
                client.get(f"https://api.github.com/repos/{slug}/readme", headers=raw_headers),
                client.get(f"https://api.github.com/repos/{slug}/releases", params={"per_page": 3}, headers=headers),
                return_exceptions=True,
            )

        root_files: list[str] = []
        if not isinstance(contents_resp, BaseException) and contents_resp.status_code == 200:
            c_json = contents_resp.json()
            if isinstance(c_json, list):
                root_files = [item.get("name", "") for item in c_json[:40]]

        readme_excerpt = ""
        if not isinstance(readme_resp, BaseException) and readme_resp.status_code == 200:
            readme_excerpt = readme_resp.text[:3500]

        releases: list[dict[str, Any]] = []
        if not isinstance(releases_resp, BaseException) and releases_resp.status_code == 200:
            r_json = releases_resp.json()
            if isinstance(r_json, list):
                releases = [
                    {"tag": r.get("tag_name"), "name": r.get("name"), "published_at": r.get("published_at")}
                    for r in r_json[:3]
                ]

        base_info["root_files"] = root_files
        base_info["readme_excerpt"] = readme_excerpt
        base_info["recent_releases"] = releases
        return base_info
