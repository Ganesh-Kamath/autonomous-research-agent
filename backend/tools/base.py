"""Base classes and schemas for the Research Tool Framework."""

import asyncio
import logging
import time
from abc import ABC, abstractmethod
from typing import Any, Generic, TypeVar

from pydantic import BaseModel, Field

from backend.config import get_settings

logger = logging.getLogger(__name__)

InputT = TypeVar("InputT", bound=BaseModel)


class ToolOutput(BaseModel):
    """Standardized structured output returned by all research tools."""

    ok: bool = True
    tool_name: str
    data: dict[str, Any] = Field(default_factory=dict)
    warnings: list[str] = Field(default_factory=list)
    error: str | None = None
    duration_ms: int = 0


class BaseTool(ABC, Generic[InputT]):
    """Abstract base class for a bounded, schema-validated research tool."""

    name: str
    description: str
    input_schema: type[InputT]
    timeout_seconds: int | None = None

    @abstractmethod
    async def _run(self, params: InputT) -> dict[str, Any]:
        """Execute tool logic with validated parameters."""

    async def execute(self, raw_params: dict[str, Any]) -> ToolOutput:
        """Validate input, enforce execution timeout, log, and return structured output."""
        settings = get_settings()
        timeout = self.timeout_seconds or settings.default_tool_timeout_seconds
        start = time.perf_counter()
        try:
            params = self.input_schema.model_validate(raw_params)
        except Exception as exc:
            return ToolOutput(
                ok=False,
                tool_name=self.name,
                error=f"Input validation failed: {exc}",
                duration_ms=int((time.perf_counter() - start) * 1000),
            )

        logger.info("Executing tool=%s timeout=%ds", self.name, timeout)
        try:
            result = await asyncio.wait_for(self._run(params), timeout=float(timeout))
            warnings = result.pop("_warnings", []) if isinstance(result, dict) else []
            return ToolOutput(
                ok=True,
                tool_name=self.name,
                data=result,
                warnings=warnings,
                duration_ms=int((time.perf_counter() - start) * 1000),
            )
        except asyncio.TimeoutError:
            logger.warning("Tool=%s timed out after %ds", self.name, timeout)
            return ToolOutput(
                ok=False,
                tool_name=self.name,
                error=f"Tool '{self.name}' timed out after {timeout}s.",
                duration_ms=int((time.perf_counter() - start) * 1000),
            )
        except Exception as exc:
            logger.exception("Tool=%s failed", self.name)
            return ToolOutput(
                ok=False,
                tool_name=self.name,
                error=f"{type(exc).__name__}: {exc}",
                duration_ms=int((time.perf_counter() - start) * 1000),
            )

    def spec(self) -> dict[str, Any]:
        """Return tool specification suitable for AI tool-calling definitions."""
        return {
            "name": self.name,
            "description": self.description,
            "input_schema": self.input_schema.model_json_schema(),
            "timeout_seconds": self.timeout_seconds or get_settings().default_tool_timeout_seconds,
        }
