"""Registry of the seven authorised research source adapters."""

from backend.browser.manager import BrowserManager
from backend.sources.base import BaseSourceAdapter, SourceAccessReport
from backend.sources.github import GitHubAdapter
from backend.sources.google import GoogleAdapter
from backend.sources.google_scholar import GoogleScholarAdapter
from backend.sources.kaggle import KaggleAdapter
from backend.sources.linkedin import LinkedInAdapter
from backend.sources.reddit import RedditAdapter
from backend.sources.youtube import YouTubeAdapter


class SourceRegistry:
    """Central registry for the 7 authorised research sources."""

    def __init__(self) -> None:
        adapters: list[BaseSourceAdapter] = [
            GoogleAdapter(),
            RedditAdapter(),
            GitHubAdapter(),
            YouTubeAdapter(),
            LinkedInAdapter(),
            GoogleScholarAdapter(),
            KaggleAdapter(),
        ]
        self._adapters: dict[str, BaseSourceAdapter] = {a.key: a for a in adapters}

    def list_keys(self) -> list[str]:
        return list(self._adapters.keys())

    def list_descriptors(self) -> list[dict]:
        return [adapter.descriptor() for adapter in self._adapters.values()]

    def get(self, key: str) -> BaseSourceAdapter:
        normalized = key.strip().lower()
        if normalized not in self._adapters:
            raise KeyError(f"Unknown source adapter '{key}'. Available: {self.list_keys()}")
        return self._adapters[normalized]

    async def check_all(
        self,
        browser: BrowserManager,
        source_keys: list[str] | None = None,
    ) -> list[SourceAccessReport]:
        """Sequentially or boundedly verify access for requested (or all 7) sources."""
        targets = (
            [self.get(k) for k in source_keys]
            if source_keys
            else list(self._adapters.values())
        )
        reports: list[SourceAccessReport] = []
        for adapter in targets:
            report = await adapter.check_access(browser)
            reports.append(report)
        return reports


_source_registry: SourceRegistry | None = None


def get_source_registry() -> SourceRegistry:
    """Return singleton SourceRegistry instance."""
    global _source_registry
    if _source_registry is None:
        _source_registry = SourceRegistry()
    return _source_registry
