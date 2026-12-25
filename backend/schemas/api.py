"""Pydantic API schemas for requests and responses."""

from datetime import datetime
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field


class HealthResponse(BaseModel):
    status: str
    app_name: str
    db_mode: str
    db_ok: bool
    db_detail: str


class StatusResponse(BaseModel):
    app_name: str
    environment: str
    database: dict[str, Any]
    sarvam: dict[str, Any]
    browser: dict[str, Any]
    registered_sources: list[str]
    registered_tools: list[str]
    stats: dict[str, int] = Field(default_factory=dict)


class BrowserSetupRequest(BaseModel):
    urls: list[str] | None = Field(
        default=None,
        description="Optional list of login URLs to open in the visible setup browser.",
    )
    source_key: str | None = Field(
        default=None,
        description="Optional single source key (e.g. 'github', 'reddit') to open its login URL.",
    )


class BrowserCheckRequest(BaseModel):
    sources: list[str] | None = Field(
        default=None,
        description="Optional subset of source keys to check; defaults to all 7 sources.",
    )
    stop_setup_browser: bool = Field(
        default=True,
        description="Close the visible setup browser before running headless checks.",
    )


class ResearchSessionCreate(BaseModel):
    title: str = Field(..., min_length=3, max_length=255)
    problem_statement: str = Field(..., min_length=10, max_length=10000)
    config_json: dict[str, Any] = Field(default_factory=dict)
    handoff_metadata: dict[str, Any] = Field(default_factory=dict)
    decompose_questions: bool = Field(
        default=False,
        description="If true and Sarvam is configured, decompose problem statement into initial research questions.",
    )


class ResearchSessionResponse(BaseModel):
    id: UUID
    title: str
    problem_statement: str
    status: str
    config_json: dict[str, Any]
    handoff_metadata: dict[str, Any]
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}
