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

        # Handoff generation for all 4 agents (grounded, no hardcoded tech stack)
        handoffs = await HandoffGenerator().generate_all(db, session)
        assert {h.target_agent for h in handoffs} == {"developer", "ui_ux", "qa", "data"}
        assert all(h.schema_version == "1.0.0" for h in handoffs)
        by_agent = {h.target_agent: h.payload_json for h in handoffs}
        assert "Build a low-RAM autonomous research agent" in by_agent["developer"]["problem_definition"]
        assert "sarvamai" not in by_agent["developer"]["dependencies"]
        assert len(by_agent["developer"]["supporting_evidence"]) >= 1
        assert len(by_agent["ui_ux"]["accessibility_considerations"]) >= 1
        assert len(by_agent["qa"]["functional_acceptance_criteria"]) >= 1
        assert len(by_agent["data"]["source_references"]) >= 1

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


@pytest.mark.asyncio
async def test_autonomous_loop_tool_visibility_observations_source_filtering_and_lifecycle() -> None:
    import json as _json
    from sqlalchemy import select
    from backend.ai.sarvam import SarvamOutputValidationError
    from backend.models import AgentExecution, ResearchQuestion, ResearchTask

    await init_db()
    factory = get_session_factory()

    async with factory() as db:
        session = ResearchSession(
            title="Source-Filtered Autonomous Session",
            problem_statement="Evaluate Python web frameworks.",
            config_json={
                "target_sources": ["github"],
                "focus_areas": ["performance", "security"],
            },
        )
        db.add(session)
        await db.commit()
        await db.refresh(session)
        sid = session.id

    captured_prompts: list[dict] = []

    async def fake_chat_structured(messages, response_model, **kwargs):
        if response_model is FullResearchPlan:
            return FullResearchPlan(
                understanding=ProblemUnderstanding(domain="Web", objectives=["Compare frameworks"]),
                tracks=[
                    ResearchTrackPlan(
                        track_name="GitHub Benchmarks",
                        rationale="Check repos",
                        questions=[
                            PlannedQuestion(
                                question_text="Which framework is fastest?",
                                target_sources=["github", "reddit"],
                                evidence_needed="benchmarks",
                            )
                        ],
                    )
                ],
            )
        if response_model is ToolDecision:
            payload = _json.loads(messages[-1]["content"])
            captured_prompts.append(payload)
            if len(captured_prompts) == 1:
                # Try unselected source first -> should be blocked by target_sources
                return ToolDecision(
                    action="call_tool",
                    tool_name="web_search",
                    tool_args={"query": "fastapi", "source": "reddit"},
                    question_index=0,
                    reasoning="Try reddit",
                )
            if len(captured_prompts) == 2:
                return ToolDecision(
                    action="call_tool",
                    tool_name="investigate_github",
                    tool_args={"repository": "tiangolo/fastapi"},
                    question_index=0,
                    followup_question="What is FastAPI's async overhead?",
                    reasoning="Inspect github repo",
                )
            # Duplicate call -> skipped, then next iter finish
            if len(captured_prompts) == 3:
                return ToolDecision(
                    action="call_tool",
                    tool_name="investigate_github",
                    tool_args={"repository": "tiangolo/fastapi"},
                    question_index=0,
                    reasoning="Duplicate",
                )
            return ToolDecision(action="finish", reasoning="Collected enough evidence")
        return SynthesisOutput(
            findings=[
                SynthesizedFindingItem(
                    title="FastAPI uses Starlette and Pydantic",
                    summary="Confirmed via GitHub repository metadata.",
                    supporting_urls=["https://github.com/tiangolo/fastapi"],
                )
            ],
            identified_gaps=[],
        )

    mock_sarvam = MagicMock()
    mock_sarvam.model = "mock-sarvam"
    mock_sarvam.last_usage = {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150}
    mock_sarvam.chat_structured = AsyncMock(side_effect=fake_chat_structured)

    mock_tools = MagicMock()
    mock_tools.list_specs.return_value = [
        {
            "name": "web_search",
            "description": "Search",
            "input_schema": {
                "properties": {
                    "query": {"type": "string"},
                    "source": {"type": "string", "enum": ["google", "reddit", "github"]},
                },
                "required": ["query"],
            },
        },
        {
            "name": "investigate_github",
            "description": "Inspect GitHub",
            "input_schema": {"properties": {"repository": {"type": "string"}}, "required": ["repository"]},
        },
        {
            "name": "search_datasets",
            "description": "Search Kaggle",
            "input_schema": {"properties": {"query": {"type": "string"}}, "required": ["query"]},
        },
    ]
    mock_tools.execute = AsyncMock(
        return_value=ToolOutput(
            ok=True,
            tool_name="investigate_github",
            data={
                "ok": True,
                "full_name": "tiangolo/fastapi",
                "url": "https://github.com/tiangolo/fastapi",
                "description": "FastAPI framework, high performance",
                "stars": 80000,
                "language": "Python",
                "license": "MIT",
            },
        )
    )

    runner = AutonomousResearchRunner(sarvam=mock_sarvam, tools=mock_tools)
    res = await runner.run_session(sid)
    assert res["status"] == "completed"
    # Only investigate_github executed once (reddit blocked, duplicate blocked)
    mock_tools.execute.assert_awaited_once()

    # Tool catalog filtered out search_datasets (kaggle not in target_sources) and filtered web_search enum
    tool_names = [t["name"] for t in captured_prompts[0]["available_tools"]]
    assert "search_datasets" not in tool_names
    ws_tool = next(t for t in captured_prompts[0]["available_tools"] if t["name"] == "web_search")
    assert ws_tool["parameters"]["source"]["enum"] == ["github"]

    # Observation digest was passed into iteration 3
    assert any(obs.get("tool") == "investigate_github" and obs.get("ok") for obs in captured_prompts[2]["recent_observations"])

    # Verify task, question, and token_usage lifecycle updates
    async with factory() as db:
        tasks = (await db.execute(select(ResearchTask).where(ResearchTask.session_id == sid))).scalars().all()
        questions = (await db.execute(select(ResearchQuestion).where(ResearchQuestion.session_id == sid))).scalars().all()
        execs = (await db.execute(select(AgentExecution).where(AgentExecution.session_id == sid))).scalars().all()

        assert all(t.status in ("completed", "partial") for t in tasks)
        assert any(q.status == "answered" and q.confidence_score is not None for q in questions)
        assert any("async overhead" in q.question_text for q in questions)
        assert any((e.token_usage or {}).get("total_tokens") == 150 for e in execs)

    # Now test partial recovery when decision fails after collecting evidence
    async with factory() as db:
        s2 = ResearchSession(title="Partial Recovery", problem_statement="Test partial synthesis")
        db.add(s2)
        await db.commit()
        await db.refresh(s2)
        sid2 = s2.id

    call_count = 0

    async def partial_chat_structured(messages, response_model, **kwargs):
        nonlocal call_count
        if response_model is FullResearchPlan:
            return FullResearchPlan(
                understanding=ProblemUnderstanding(domain="Test", objectives=["Test"]),
                tracks=[ResearchTrackPlan(track_name="T", rationale="R", questions=[PlannedQuestion(question_text="Q?", target_sources=["github"], evidence_needed="e")])],
            )
        if response_model is ToolDecision:
            call_count += 1
            if call_count == 1:
                return ToolDecision(action="call_tool", tool_name="investigate_github", tool_args={"repository": "tiangolo/fastapi"})
            raise SarvamOutputValidationError("Bad JSON")
        return SynthesisOutput(findings=[], identified_gaps=["Interrupted"])

    mock_sarvam.chat_structured = AsyncMock(side_effect=partial_chat_structured)
    res2 = await AutonomousResearchRunner(sarvam=mock_sarvam, tools=mock_tools).run_session(sid2)
    assert res2["status"] == "partial"

    await close_db()


@pytest.mark.asyncio
async def test_startup_crash_recovery_marks_running_as_interrupted() -> None:
    from backend.main import recover_interrupted_sessions

    await init_db()
    factory = get_session_factory()
    async with factory() as db:
        s_running = ResearchSession(title="Crashed", problem_statement="Was running", status="running")
        s_done = ResearchSession(title="Done", problem_statement="Finished", status="completed")
        db.add_all([s_running, s_done])
        await db.commit()
        r_id, d_id = s_running.id, s_done.id

    recovered = await recover_interrupted_sessions()
    assert recovered >= 1

    async with factory() as db:
        r_row = await db.get(ResearchSession, r_id)
        d_row = await db.get(ResearchSession, d_id)
        assert r_row is not None and r_row.status == "interrupted"
        assert d_row is not None and d_row.status == "completed"

    await close_db()
