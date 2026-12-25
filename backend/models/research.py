"""Core ORM models for the Autonomous Research & Intelligence Engine."""

from datetime import datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from backend.models.base import Base, JSONType, TimestampMixin, utcnow


class ResearchSession(Base, TimestampMixin):
    """Top-level research engagement, designed for multi-agent handoffs."""

    __tablename__ = "research_sessions"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    problem_statement: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(50), default="created", nullable=False, index=True)
    config_json: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)
    handoff_metadata: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)

    tasks: Mapped[list["ResearchTask"]] = relationship(
        back_populates="session", cascade="all, delete-orphan"
    )
    questions: Mapped[list["ResearchQuestion"]] = relationship(
        back_populates="session", cascade="all, delete-orphan"
    )
    findings: Mapped[list["ResearchFinding"]] = relationship(
        back_populates="session", cascade="all, delete-orphan"
    )
    evidence_records: Mapped[list["EvidenceRecord"]] = relationship(
        back_populates="session", cascade="all, delete-orphan"
    )
    reports: Mapped[list["ResearchReport"]] = relationship(
        back_populates="session", cascade="all, delete-orphan"
    )
    executions: Mapped[list["AgentExecution"]] = relationship(
        back_populates="session", cascade="all, delete-orphan"
    )
    checkpoints: Mapped[list["ResearchCheckpoint"]] = relationship(
        back_populates="session", cascade="all, delete-orphan"
    )
    handoffs: Mapped[list["HandoffPackage"]] = relationship(
        back_populates="session", cascade="all, delete-orphan"
    )


class ResearchTask(Base, TimestampMixin):
    """Discrete unit of research work within a session."""

    __tablename__ = "research_tasks"
    __table_args__ = (
        Index("ix_research_tasks_session_status", "session_id", "status"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    session_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("research_sessions.id", ondelete="CASCADE"), nullable=False
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    task_type: Mapped[str] = mapped_column(String(64), default="general", nullable=False)
    status: Mapped[str] = mapped_column(String(50), default="pending", nullable=False, index=True)
    priority: Mapped[int] = mapped_column(Integer, default=5, nullable=False)
    assigned_agent: Mapped[str | None] = mapped_column(String(100), nullable=True)
    result_summary: Mapped[str | None] = mapped_column(Text, nullable=True)

    session: Mapped["ResearchSession"] = relationship(back_populates="tasks")
    questions: Mapped[list["ResearchQuestion"]] = relationship(back_populates="task")


class ResearchQuestion(Base, TimestampMixin):
    """Decomposed sub-question being investigated."""

    __tablename__ = "research_questions"
    __table_args__ = (
        Index("ix_research_questions_session_status", "session_id", "status"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    session_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("research_sessions.id", ondelete="CASCADE"), nullable=False
    )
    task_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("research_tasks.id", ondelete="SET NULL"), nullable=True
    )
    question_text: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(50), default="open", nullable=False, index=True)
    answer_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    confidence_score: Mapped[float | None] = mapped_column(Float, nullable=True)

    session: Mapped["ResearchSession"] = relationship(back_populates="questions")
    task: Mapped["ResearchTask | None"] = relationship(back_populates="questions")


class ResearchSource(Base, TimestampMixin):
    """Registered authorised research source adapter."""

    __tablename__ = "research_sources"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    adapter_key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    base_url: Mapped[str] = mapped_column(String(512), nullable=False)
    requires_auth: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    is_enabled: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    rate_limit_seconds: Mapped[float] = mapped_column(Float, default=1.0, nullable=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)


class ResearchFinding(Base, TimestampMixin):
    """Synthesized insight or verified claim produced during research."""

    __tablename__ = "research_findings"
    __table_args__ = (
        Index("ix_research_findings_session_type", "session_id", "finding_type"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    session_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("research_sessions.id", ondelete="CASCADE"), nullable=False
    )
    question_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("research_questions.id", ondelete="SET NULL"), nullable=True
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    finding_type: Mapped[str] = mapped_column(String(64), default="insight", nullable=False)
    confidence_score: Mapped[float] = mapped_column(Float, default=0.5, nullable=False)
    is_verified: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    confidence_factors_json: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)
    structured_data: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)

    session: Mapped["ResearchSession"] = relationship(back_populates="findings")


class EvidenceRecord(Base):
    """Raw/sanitized evidence captured from an external source."""

    __tablename__ = "evidence_records"
    __table_args__ = (
        Index("ix_evidence_records_session_captured", "session_id", "captured_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    session_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("research_sessions.id", ondelete="CASCADE"), nullable=False
    )
    finding_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("research_findings.id", ondelete="SET NULL"), nullable=True
    )
    source_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("research_sources.id", ondelete="SET NULL"), nullable=True
    )
    question_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("research_questions.id", ondelete="SET NULL"), nullable=True
    )
    url: Mapped[str] = mapped_column(String(2048), nullable=False)
    title: Mapped[str] = mapped_column(String(512), default="", nullable=False)
    source_platform: Mapped[str] = mapped_column(String(64), default="web", nullable=False)
    evidence_type: Mapped[str] = mapped_column(String(64), default="webpage", nullable=False)
    reliability_score: Mapped[float] = mapped_column(Float, default=0.5, nullable=False)
    excerpt: Mapped[str] = mapped_column(Text, default="", nullable=False)
    content_hash: Mapped[str | None] = mapped_column(String(128), nullable=True, index=True)
    trust_level: Mapped[str] = mapped_column(String(50), default="untrusted_external_data", nullable=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)
    captured_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    session: Mapped["ResearchSession"] = relationship(back_populates="evidence_records")


class ResearchReport(Base, TimestampMixin):
    """Generated actionable research report or implementation specification."""

    __tablename__ = "research_reports"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    session_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("research_sessions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    report_type: Mapped[str] = mapped_column(String(64), default="research_report", nullable=False)
    format: Mapped[str] = mapped_column(String(32), default="markdown", nullable=False)
    content_markdown: Mapped[str] = mapped_column(Text, default="", nullable=False)
    structured_spec: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)
    handoff_ready: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)

    session: Mapped["ResearchSession"] = relationship(back_populates="reports")


class AgentExecution(Base):
    """Audit log of AI / tool / agent execution steps."""

    __tablename__ = "agent_executions"
    __table_args__ = (
        Index("ix_agent_executions_session_started", "session_id", "started_at"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    session_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("research_sessions.id", ondelete="CASCADE"), nullable=True
    )
    task_id: Mapped[UUID | None] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("research_tasks.id", ondelete="SET NULL"), nullable=True
    )
    agent_name: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    step_name: Mapped[str] = mapped_column(String(150), nullable=False)
    status: Mapped[str] = mapped_column(String(50), default="started", nullable=False)
    model_used: Mapped[str | None] = mapped_column(String(128), nullable=True)
    input_summary: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)
    output_summary: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    token_usage: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    session: Mapped["ResearchSession | None"] = relationship(back_populates="executions")


class BrowserAccessStatus(Base):
    """Tracks authentication & access status per source in the isolated browser profile."""

    __tablename__ = "browser_access_statuses"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    source_key: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(50), default="unknown", nullable=False)
    is_authenticated: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    detail: Mapped[str] = mapped_column(Text, default="", nullable=False)
    metadata_json: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class ResearchCheckpoint(Base):
    """Persistent checkpoint enabling pause, resume, cancellation, and crash recovery."""

    __tablename__ = "research_checkpoints"
    __table_args__ = (
        Index("ix_research_checkpoints_session_iter", "session_id", "iteration"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    session_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("research_sessions.id", ondelete="CASCADE"), nullable=False
    )
    iteration: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    status: Mapped[str] = mapped_column(String(50), default="running", nullable=False)
    state_summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    compact_context_json: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)
    visited_urls_json: Mapped[list[str]] = mapped_column(JSONType, default=list, nullable=False)
    source_counts_json: Mapped[dict[str, int]] = mapped_column(JSONType, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    session: Mapped["ResearchSession"] = relationship(back_populates="checkpoints")


class HandoffPackage(Base):
    """Versioned structured handoff package for downstream specialised agents."""

    __tablename__ = "handoff_packages"
    __table_args__ = (
        Index("ix_handoff_packages_session_agent", "session_id", "target_agent"),
    )

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True, default=uuid4)
    session_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True), ForeignKey("research_sessions.id", ondelete="CASCADE"), nullable=False
    )
    target_agent: Mapped[str] = mapped_column(String(64), nullable=False)
    schema_version: Mapped[str] = mapped_column(String(32), default="1.0.0", nullable=False)
    payload_json: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)

    session: Mapped["ResearchSession"] = relationship(back_populates="handoffs")
