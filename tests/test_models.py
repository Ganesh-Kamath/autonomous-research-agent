"""Tests for SQLAlchemy ORM models and relationships."""

import pytest
from sqlalchemy import select

from backend.database.session import close_db, get_session_factory, init_db
from backend.models import (
    AgentExecution,
    BrowserAccessStatus,
    EvidenceRecord,
    ResearchFinding,
    ResearchQuestion,
    ResearchReport,
    ResearchSession,
    ResearchSource,
    ResearchTask,
)


@pytest.mark.asyncio
async def test_all_models_persist_and_relate() -> None:
    await init_db()
    factory = get_session_factory()
    async with factory() as db:
        session = ResearchSession(
            title="AI Agent Market Gap",
            problem_statement="Analyze developer pain points in autonomous research tools.",
            config_json={"max_tabs": 3},
            handoff_metadata={"target_agent": "SpecWriter"},
        )
        db.add(session)
        await db.flush()

        task = ResearchTask(
            session_id=session.id,
            title="Search GitHub repos",
            task_type="github_investigation",
            priority=1,
        )
        source = ResearchSource(
            name="GitHub",
            adapter_key="github",
            base_url="https://github.com",
            requires_auth=False,
        )
        db.add_all([task, source])
        await db.flush()

        question = ResearchQuestion(
            session_id=session.id,
            task_id=task.id,
            question_text="What open-source research agents exist?",
        )
        db.add(question)
        await db.flush()

        finding = ResearchFinding(
            session_id=session.id,
            question_id=question.id,
            title="High demand for local-first browser isolation",
            summary="Developers avoid tools that touch their personal Chrome profile.",
            confidence_score=0.85,
        )
        db.add(finding)
        await db.flush()

        evidence = EvidenceRecord(
            session_id=session.id,
            finding_id=finding.id,
            source_id=source.id,
            url="https://github.com/example/repo",
            title="Example Repo",
            excerpt="Uses isolated Playwright context.",
            content_hash="abc123",
        )
        report = ResearchReport(
            session_id=session.id,
            title="Initial Findings",
            content_markdown="# Findings\n- Isolated browser profiles matter.",
            handoff_ready=True,
        )
        execution = AgentExecution(
            session_id=session.id,
            task_id=task.id,
            agent_name="ResearchPlanner",
            step_name="initial_plan",
            status="completed",
            duration_ms=42,
        )
        browser_status = BrowserAccessStatus(
            source_key="github",
            status="accessible",
            is_authenticated=False,
            detail="OK",
        )
        db.add_all([evidence, report, execution, browser_status])
        await db.commit()

        fetched = (
            await db.execute(select(ResearchSession).where(ResearchSession.id == session.id))
        ).scalar_one()
        assert fetched.title == "AI Agent Market Gap"
        assert fetched.handoff_metadata["target_agent"] == "SpecWriter"

    await close_db()
