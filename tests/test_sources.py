"""Tests for the seven authorised research source adapters."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from backend.sources.github import GitHubAdapter
from backend.sources.registry import SourceRegistry


def test_source_registry_has_seven_sources() -> None:
    registry = SourceRegistry()
    keys = registry.list_keys()
    assert len(keys) == 7
    assert set(keys) == {
        "google",
        "reddit",
        "github",
        "youtube",
        "linkedin",
        "google_scholar",
        "kaggle",
    }


def test_source_adapters_build_valid_search_urls() -> None:
    registry = SourceRegistry()
    for key in registry.list_keys():
        adapter = registry.get(key)
        url = adapter.build_search_url("autonomous research agent")
        assert url.startswith("https://")
        assert "autonomous" in url


@pytest.mark.asyncio
async def test_github_adapter_official_api_mocked() -> None:
    adapter = GitHubAdapter()
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.json.return_value = {
        "items": [
            {
                "full_name": "langchain-ai/open_deep_research",
                "html_url": "https://github.com/langchain-ai/open_deep_research",
                "description": "Open deep research agent",
                "stargazers_count": 1000,
                "language": "Python",
                "forks_count": 120,
                "updated_at": "2026-01-01T00:00:00Z",
            }
        ]
    }
    mock_client = AsyncMock()
    mock_client.__aenter__.return_value.get = AsyncMock(return_value=mock_resp)

    with patch("httpx.AsyncClient", return_value=mock_client):
        result = await adapter.search("deep research", browser=MagicMock(), limit=5)

    assert result.ok is True
    assert len(result.items) == 1
    assert result.items[0].title == "langchain-ai/open_deep_research"
    assert result.items[0].metadata["stars"] == 1000


def test_source_html_parsers_extract_titles_urls_snippets_and_handle_empty_malformed() -> None:
    from backend.sources.google import parse_google_html
    from backend.sources.google_scholar import parse_google_scholar_html
    from backend.sources.kaggle import parse_kaggle_html
    from backend.sources.linkedin import parse_linkedin_html
    from backend.sources.reddit import parse_old_reddit_html, parse_reddit_json
    from backend.sources.youtube import parse_youtube_html

    # Google
    g_html = '<div class="g"><a href="/url?q=https://fastapi.tiangolo.com/"><h3>FastAPI Docs</h3></a><div class="VwiC3b">Modern Python web framework.</div></div>'
    g_items = parse_google_html(g_html, limit=5)
    assert len(g_items) == 1
    assert g_items[0].url == "https://fastapi.tiangolo.com/"
    assert "Modern Python" in g_items[0].snippet

    # Reddit JSON + Old Reddit HTML
    r_json = {"data": {"children": [{"data": {"title": "Best Python agent?", "permalink": "/r/LocalLLaMA/comments/xyz", "selftext": "Looking for 16GB RAM tools", "subreddit_name_prefixed": "r/LocalLLaMA", "score": 42}}]}}
    r_items = parse_reddit_json(r_json, limit=5)
    assert len(r_items) == 1 and r_items[0].metadata["score"] == 42
    r_html = '<div class="search-result"><a class="search-title" href="/r/python/comments/1">Async Tips</a><div class="search-result-body">Use gather</div></div>'
    assert parse_old_reddit_html(r_html, limit=5)[0].title == "Async Tips"

    # YouTube ytInitialData
    yt_html = '<script>var ytInitialData = {"contents":{"videoRenderer":{"videoId":"abc123","title":{"runs":[{"text":"Deep Research Demo"}]},"ownerText":{"runs":[{"text":"AI Lab"}]},"lengthText":{"simpleText":"10:12"},"viewCountText":{"simpleText":"5K views"}}}};</script>'
    yt_items = parse_youtube_html(yt_html, limit=5)
    assert len(yt_items) == 1 and yt_items[0].url == "https://www.youtube.com/watch?v=abc123"
    assert yt_items[0].metadata["channel"] == "AI Lab"

    # LinkedIn
    li_html = '<main><ul><li><a href="/posts/jane_ai-agents">Jane Doe on Agents</a><p>Enterprise workflow automation</p></li></ul></main>'
    li_items = parse_linkedin_html(li_html, limit=5)
    assert len(li_items) == 1 and "linkedin.com/posts/" in li_items[0].url

    # Google Scholar
    gs_html = '<div class="gs_ri"><h3 class="gs_rt"><a href="https://arxiv.org/abs/2501.00001">Agentic Systems</a></h3><div class="gs_a">Smith et al. 2025</div><div class="gs_rs">Survey of autonomous agents.</div></div>'
    gs_items = parse_google_scholar_html(gs_html, fallback_url="https://scholar.google.com", limit=5)
    assert len(gs_items) == 1 and "Survey" in gs_items[0].snippet

    # Kaggle
    kg_html = '<li><a href="/datasets/kaggle/titanic">Titanic Dataset</a><span>Classic ML dataset</span></li>'
    kg_items = parse_kaggle_html(kg_html, limit=5)
    assert len(kg_items) == 1 and kg_items[0].metadata["owner"] == "kaggle"

    # Empty / malformed HTML should never crash
    for fn in (parse_google_html, parse_old_reddit_html, parse_youtube_html, parse_linkedin_html, parse_kaggle_html):
        assert fn("<html><body><div>broken", limit=5) == []
    assert parse_google_scholar_html("<html>broken", fallback_url="https://scholar.google.com", limit=5) == []


@pytest.mark.asyncio
async def test_github_deep_investigation_parallel_mocked() -> None:
    adapter = GitHubAdapter()

    async def fake_get(url: str, **kwargs):
        resp = MagicMock()
        resp.status_code = 200
        if url.endswith("/repos/org/repo"):
            resp.json.return_value = {"full_name": "org/repo", "html_url": "https://github.com/org/repo", "stargazers_count": 50}
        elif url.endswith("/contents"):
            resp.json.return_value = [{"name": "README.md"}, {"name": "pyproject.toml"}]
        elif url.endswith("/readme"):
            resp.text = "# Org Repo\nFast tool"
        elif url.endswith("/releases"):
            resp.json.return_value = [{"tag_name": "v1.0.0", "name": "Initial", "published_at": "2026-01-01"}]
        return resp

    mock_client = AsyncMock()
    mock_client.__aenter__.return_value.get = AsyncMock(side_effect=fake_get)
    with patch("httpx.AsyncClient", return_value=mock_client):
        info = await adapter.investigate_repository_deep("org/repo")
    assert info["ok"] is True
    assert "README.md" in info["root_files"]
    assert "Fast tool" in info["readme_excerpt"]
    assert info["recent_releases"][0]["tag"] == "v1.0.0"
