"""Reusable registry for all research tools."""

from typing import Any

from backend.tools.base import BaseTool, ToolOutput
from backend.tools.builtin import (
    BrowserInteractTool,
    BrowserNavigateTool,
    BrowserSearchTool,
    ExtractLinksTool,
    ExtractPageTool,
    InvestigateGitHubTool,
    ReadPdfTool,
    SearchAcademicPapersTool,
    SearchDatasetsTool,
    InspectVideoTool,
    InvestigateGitHubDeepTool,
    InvestigateGitHubTool,
    InspectDatasetCsvTool,
    ReadPdfTool,
    RunSafeExperimentTool,
    SearchAcademicPapersTool,
    SearchArxivTool,
    SearchDatasetsTool,
    VerifySourceAccessTool,
    WebSearchTool,
)


class ToolRegistry:
    """Central registry for schema-validated, timeout-bounded research tools."""

    def __init__(self, register_defaults: bool = True) -> None:
        self._tools: dict[str, BaseTool[Any]] = {}
        if register_defaults:
            for tool in (
                WebSearchTool(),
                BrowserNavigateTool(),
                BrowserSearchTool(),
                BrowserInteractTool(),
                ExtractPageTool(),
                ExtractLinksTool(),
                ReadPdfTool(),
                InvestigateGitHubTool(),
                SearchAcademicPapersTool(),
                SearchDatasetsTool(),
                InspectVideoTool(),
                VerifySourceAccessTool(),
                InvestigateGitHubDeepTool(),
                SearchArxivTool(),
                InspectDatasetCsvTool(),
                RunSafeExperimentTool(),
            ):
                self.register(tool)

    def register(self, tool: BaseTool[Any]) -> None:
        self._tools[tool.name] = tool

    def get(self, name: str) -> BaseTool[Any]:
        if name not in self._tools:
            raise KeyError(f"Unknown tool '{name}'. Available: {self.list_names()}")
        return self._tools[name]

    def list_names(self) -> list[str]:
        return list(self._tools.keys())

    def list_specs(self) -> list[dict[str, Any]]:
        return [tool.spec() for tool in self._tools.values()]

    async def execute(self, name: str, params: dict[str, Any]) -> ToolOutput:
        if name not in self._tools:
            return ToolOutput(
                ok=False,
                tool_name=name,
                error=f"Unknown tool '{name}'.",
            )
        return await self._tools[name].execute(params)


_tool_registry: ToolRegistry | None = None


def get_tool_registry() -> ToolRegistry:
    """Return singleton ToolRegistry instance."""
    global _tool_registry
    if _tool_registry is None:
        _tool_registry = ToolRegistry()
    return _tool_registry
