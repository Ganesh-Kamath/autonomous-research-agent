"""YouTube source adapter."""

import json
import re
from typing import Any
from urllib.parse import quote_plus

import httpx
from bs4 import BeautifulSoup

from backend.browser.manager import BrowserManager
from backend.sources.base import BaseSourceAdapter, SourceSearchItem, SourceSearchResult

_YT_INITIAL_DATA_RE = re.compile(r"var\s+ytInitialData\s*=\s*(\{.*?\});", re.DOTALL)
_YT_PLAYER_RE = re.compile(r"var\s+ytInitialPlayerResponse\s*=\s*(\{.*?\});", re.DOTALL)


def _walk_video_renderers(obj: Any, out: list[dict[str, Any]]) -> None:
    if isinstance(obj, dict):
        if "videoRenderer" in obj and isinstance(obj["videoRenderer"], dict):
            out.append(obj["videoRenderer"])
        else:
            for v in obj.values():
                _walk_video_renderers(v, out)
    elif isinstance(obj, list):
        for item in obj:
            _walk_video_renderers(item, out)


def parse_youtube_html(html: str, limit: int = 10) -> list[SourceSearchItem]:
    """Extract YouTube search results from ytInitialData JSON or fallback anchor tags."""
    items: list[SourceSearchItem] = []
    seen: set[str] = set()

    match = _YT_INITIAL_DATA_RE.search(html)
    if match:
        try:
            data = json.loads(match.group(1))
            renderers: list[dict[str, Any]] = []
            _walk_video_renderers(data, renderers)
            for vr in renderers:
                vid = vr.get("videoId")
                if not vid:
                    continue
                full_url = f"https://www.youtube.com/watch?v={vid}"
                if full_url in seen:
                    continue
                runs = ((vr.get("title") or {}).get("runs")) or []
                title = "".join(r.get("text", "") for r in runs).strip()
                if not title:
                    continue
                seen.add(full_url)
                channel_runs = ((vr.get("ownerText") or {}).get("runs")) or []
                channel = "".join(r.get("text", "") for r in channel_runs).strip()
                snip_runs = ((vr.get("detailedMetadataSnippets") or [{}])[0].get("snippetText") or {}).get("runs") or []
                snippet = "".join(r.get("text", "") for r in snip_runs).strip()
                duration = ((vr.get("lengthText") or {}).get("simpleText")) or ""
                views = ((vr.get("viewCountText") or {}).get("simpleText")) or ""
                items.append(
                    SourceSearchItem(
                        title=title[:220],
                        url=full_url,
                        snippet=(snippet or f"{channel} • {duration} • {views}").strip(" •")[:350],
                        source_key="youtube",
                        metadata={"channel": channel, "duration": duration, "views": views},
                    )
                )
                if len(items) >= limit:
                    return items
        except Exception:
            pass

    soup = BeautifulSoup(html, "lxml")
    for a in soup.find_all("a", href=True):
        href = str(a["href"])
        if not href.startswith("/watch?v="):
            continue
        full_url = f"https://www.youtube.com{href.split('&')[0]}"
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
                source_key="youtube",
            )
        )
        if len(items) >= limit:
            break
    return items


class YouTubeAdapter(BaseSourceAdapter):
    key = "youtube"
    name = "YouTube"
    base_url = "https://www.youtube.com"
    check_url = "https://www.youtube.com"
    requires_auth = False
    rate_limit_seconds = 1.5
    supports_official_api = False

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

            try:
                await page.wait_for_selector("ytd-video-renderer, a[href^='/watch?v=']", timeout=5000)
            except Exception:
                pass

            html = await page.content()
            items = parse_youtube_html(html, limit=limit)
            return SourceSearchResult(
                ok=True,
                source_key=self.key,
                query=query,
                items=items,
                access_status=status,
            )

    async def inspect_video(self, video_url: str, browser: BrowserManager) -> dict[str, Any]:
        """Extract title, metadata, and permitted captions (if available) for a YouTube video."""
        await self._respect_rate_limit()
        async with browser.acquire_page() as page:
            nav = await browser.navigate(page, video_url)
            if not nav.ok:
                return {"ok": False, "url": video_url, "error": nav.error}
            meta = await browser.extract_metadata(page)
            html = await page.content()

            transcript_text = ""
            m = _YT_PLAYER_RE.search(html)
            if m:
                try:
                    player = json.loads(m.group(1))
                    tracks = (
                        ((player.get("captions") or {}).get("playerCaptionsTracklistRenderer") or {}).get("captionTracks")
                        or []
                    )
                    if tracks and tracks[0].get("baseUrl"):
                        async with httpx.AsyncClient(timeout=10.0) as client:
                            cap_resp = await client.get(tracks[0]["baseUrl"])
                            if cap_resp.status_code == 200:
                                cap_soup = BeautifulSoup(cap_resp.text, "lxml")
                                transcript_text = " ".join(cap_soup.get_text(" ", strip=True).split())[:4000]
                except Exception:
                    transcript_text = ""

            return {
                "ok": True,
                "url": nav.final_url,
                "title": meta.get("title", ""),
                "description": meta.get("description", ""),
                "keywords": meta.get("keywords", ""),
                "transcript_excerpt": transcript_text,
                "transcript_available": bool(transcript_text),
                "observation_scope": "transcript_and_metadata" if transcript_text else "metadata_only",
            }
