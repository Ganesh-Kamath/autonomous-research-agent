"""Authorised research source adapters package."""

from backend.sources.base import (
    BaseSourceAdapter,
    SourceAccessReport,
    SourceSearchItem,
    SourceSearchResult,
)
from backend.sources.github import GitHubAdapter
from backend.sources.google import GoogleAdapter
from backend.sources.google_scholar import GoogleScholarAdapter
from backend.sources.kaggle import KaggleAdapter
from backend.sources.linkedin import LinkedInAdapter
from backend.sources.reddit import RedditAdapter
from backend.sources.registry import SourceRegistry, get_source_registry
from backend.sources.youtube import YouTubeAdapter

__all__ = [
    "BaseSourceAdapter",
    "SourceSearchItem",
    "SourceSearchResult",
    "SourceAccessReport",
    "GoogleAdapter",
    "RedditAdapter",
    "GitHubAdapter",
    "YouTubeAdapter",
    "LinkedInAdapter",
    "GoogleScholarAdapter",
    "KaggleAdapter",
    "SourceRegistry",
    "get_source_registry",
]
