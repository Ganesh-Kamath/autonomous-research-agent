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
