"""Tests for planning, evidence extraction/deduplication, verification, loop resumption, reports, and handoffs."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from backend.agent.analyzer import (
    EvidenceAnalyzer,
    EvidenceExtractor,
    SynthesisOutput,
    SynthesizedFindingItem,
    compute_transparent_confidence,
)
from backend.agent.loop import AutonomousResearchRunner, ToolDecision
from backend.agent.planner import (
    FullResearchPlan,
    PlannedQuestion,
    ProblemUnderstanding,
    ResearchPlanner,
    ResearchTrackPlan,
)
from backend.database.session import close_db, get_session_factory, init_db
from backend.handoffs import HandoffGenerator
from backend.models import EvidenceRecord, ResearchCheckpoint, ResearchSession
from backend.reports.generator import ReportGenerator
from backend.tools.base import ToolOutput


@pytest.mark.asyncio
async def test_planning_evidence_dedup_verification_report_and_handoffs() -> None:
    await init_db()
    factory = get_session_factory()

    mock_plan = FullResearchPlan(
        understanding=ProblemUnderstanding(
            domain="Developer Tools",
            objectives=["Evaluate local-first research agents"],
            missing_information=["Pricing tiers"],
            assumptions=["Windows 11 16GB RAM target"],
            needed_evidence=["GitHub repos and user pain points"],
        ),
        tracks=[
            ResearchTrackPlan(
                track_name="Open Source Implementations",
                task_type="technical",
                rationale="Assess existing Python frameworks",
                questions=[
                    PlannedQuestion(
                        question_text="Which open-source Python research agents exist?",
                        target_sources=["github", "reddit"],
                        evidence_needed="Repository metadata and community feedback",
                        priority=1,
                        effort_estimate="medium",
                    )
                ],
            )
        ],
    )

    mock_sarvam = MagicMock()
    mock_sarvam.model = "mock-sarvam"
    mock_sarvam.chat_structured = AsyncMock(return_value=mock_plan)

    async with factory() as db:
        session = ResearchSession(
            title="Local-First Research Agent",
            problem_statement="Build a low-RAM autonomous research agent for Windows.",
        )
        db.add(session)
        await db.commit()
        await db.refresh(session)

        planner = ResearchPlanner(sarvam=mock_sarvam)
        plan = await planner.create_plan(db, session)
        assert len(plan.tracks) == 1

        # Evidence extraction & deduplication
        extractor = EvidenceExtractor()
        tool_payload = {
            "items": [
                {
                    "url": "https://github.com/example/agent",
                    "title": "Example Agent",
                    "snippet": "A lightweight Python research agent using Playwright and SQLite for local execution.",
                    "source_key": "github",
                },
                {
                    "url": "https://github.com/example/agent",  # Duplicate URL
                    "title": "Example Agent",
                    "snippet": "A lightweight Python research agent using Playwright and SQLite for local execution.",
                    "source_key": "github",
                },
                {
                    "url": "https://www.reddit.com/r/LocalLLaMA/comments/123",
                    "title": "Pain points with research tools",
                    "snippet": "Users complain that tools freeze on 16GB RAM laptops when opening too many browser tabs.",
                    "source_key": "reddit",
                },
            ]
        }
        ev1 = await extractor.extract_from_tool_output(db, session.id, "web_search", tool_payload)
        assert len(ev1) == 2  # Duplicate URL was deduplicated

        # Transparent confidence scoring
        factors = compute_transparent_confidence(ev1)
        assert 0.0 < factors.overall_score <= 1.0
        assert "2 independent platform" in factors.rationale

        # Synthesis & verification
        mock_sarvam.chat_structured = AsyncMock(
            return_value=SynthesisOutput(
                findings=[
                    SynthesizedFindingItem(
                        title="Tab concurrency must be bounded on 16GB RAM",
                        summary="Both GitHub implementations and Reddit user feedback confirm tab limits prevent OOM.",
                        finding_type="pain_point",
                        supporting_urls=[
                            "https://github.com/example/agent",
                            "https://www.reddit.com/r/LocalLLaMA/comments/123",
                        ],
                        is_opinion_or_unverified=False,
                    )
                ],
                identified_gaps=["Pricing comparison not yet collected"],
            )
        )
        analyzer = EvidenceAnalyzer(sarvam=mock_sarvam)
        findings = await analyzer.analyze_and_synthesize(db, session)
        assert len(findings) == 1
        assert findings[0].is_verified is True

        # Report generation + PDF export
        report = await ReportGenerator().generate_report(db, session)
        assert "# Local-First Research Agent" in report.content_markdown
        assert "Tab concurrency must be bounded" in report.content_markdown
        pdf_bytes = ReportGenerator().export_pdf_bytes(report)
        assert pdf_bytes.startswith(b"%PDF-")

        # Handoff generation for all 4 agents
        handoffs = await HandoffGenerator().generate_all(db, session)
        assert {h.target_agent for h in handoffs} == {"developer", "ui_ux", "qa", "data"}
        assert all(h.schema_version == "1.0.0" for h in handoffs)

    await close_db()


@pytest.mark.asyncio
async def test_autonomous_loop_and_checkpoint_resumption() -> None:
    await init_db()
    factory = get_session_factory()

    async with factory() as db:
        session = ResearchSession(
            title="Resume Test Session",
            problem_statement="Test checkpoint resumption across tool calls.",
        )
        db.add(session)
        await db.commit()
        await db.refresh(session)
        sid = session.id

        # Seed a checkpoint at iteration 0
        db.add(
            ResearchCheckpoint(
                session_id=sid,
                iteration=0,
                status="running",
                state_summary="[Iter 0] web_search ok=True",
                visited_urls_json=['web_search:{"query": "old"}'],
                source_counts_json={"google": 1},
            )
        )
        await db.commit()

    mock_sarvam = MagicMock()
    mock_sarvam.model = "mock-sarvam"
    # 1) Plan -> 2) Call tool -> 3) Finish -> 4) Synthesize
    mock_sarvam.chat_structured = AsyncMock(
        side_effect=[
            FullResearchPlan(
                understanding=ProblemUnderstanding(domain="Test", objectives=["Test resume"]),
                tracks=[
                    ResearchTrackPlan(
                        track_name="Track 1",
                        rationale="Check",
                        questions=[PlannedQuestion(question_text="Q1?", target_sources=["github"], evidence_needed="repo")],
                    )
                ],
            ),
            ToolDecision(
                action="call_tool",
                tool_name="investigate_github",
                tool_args={"repository": "example/repo"},
                question_index=0,
                reasoning="Inspect repo",
            ),
            ToolDecision(action="finish", reasoning="Done"),
            SynthesisOutput(findings=[], identified_gaps=["Limited sample"]),
        ]
    )

    mock_tools = MagicMock()
    mock_tools.list_specs.return_value = [{"name": "investigate_github", "description": "Inspect GitHub"}]
    mock_tools.execute = AsyncMock(
        return_value=ToolOutput(
            ok=True,
            tool_name="investigate_github",
            data={
                "ok": True,
                "full_name": "example/repo",
                "url": "https://github.com/example/repo",
                "description": "Test repo",
                "stars": 10,
                "language": "Python",
                "license": "MIT",
            },
        )
    )

    runner = AutonomousResearchRunner(sarvam=mock_sarvam, tools=mock_tools)
    res = await runner.run_session(sid, resume=True)
    assert res["status"] == "completed"
    mock_tools.execute.assert_awaited_once()

    await close_db()
