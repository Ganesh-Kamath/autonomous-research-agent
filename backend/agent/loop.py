"""Bounded autonomous research loop with checkpointing, pause/resume/cancel, and SSE."""

import asyncio
import json
import logging
import time
from collections import defaultdict
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.agent.analyzer import EvidenceAnalyzer, EvidenceExtractor
from backend.agent.planner import ResearchPlanner
from backend.ai.sarvam import SarvamService, get_sarvam_service
from backend.config import get_settings
from backend.database import get_session_factory
from backend.models.research import (
    AgentExecution,
    EvidenceRecord,
    ResearchCheckpoint,
    ResearchQuestion,
    ResearchSession,
)
from backend.tools.registry import ToolRegistry, get_tool_registry

logger = logging.getLogger(__name__)


class ToolDecision(BaseModel):
    """Structured next-action decision from Sarvam AI during the research loop."""

    action: Literal["call_tool", "finish"]
    tool_name: str | None = None
    tool_args: dict[str, Any] = Field(default_factory=dict)
    question_index: int | None = None
    reasoning: str = ""


class ResearchProgressBus:
    """In-memory pub/sub for streaming SSE progress events per session."""

    def __init__(self) -> None:
        self._subscribers: dict[str, list[asyncio.Queue[dict[str, Any]]]] = defaultdict(list)

    def publish(self, session_id: str, event_type: str, payload: dict[str, Any]) -> None:
        event = {
            "event": event_type,
            "session_id": session_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "data": payload,
        }
        for q in list(self._subscribers.get(session_id, [])):
            q.put_nowait(event)

    async def subscribe(self, session_id: str) -> AsyncIterator[str]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
        self._subscribers[session_id].append(queue)
        try:
            while True:
                event = await queue.get()
                yield f"event: {event['event']}\ndata: {json.dumps(event)}\n\n"
                if event["event"] in ("completed", "failed", "cancelled", "paused"):
                    break
        finally:
            if queue in self._subscribers.get(session_id, []):
                self._subscribers[session_id].remove(queue)


_progress_bus = ResearchProgressBus()


def get_progress_bus() -> ResearchProgressBus:
    return _progress_bus


class AutonomousResearchRunner:
    """Executes the bounded tool-use research loop with persistent checkpointing."""

    def __init__(
        self,
        sarvam: SarvamService | None = None,
        tools: ToolRegistry | None = None,
        planner: ResearchPlanner | None = None,
        extractor: EvidenceExtractor | None = None,
        analyzer: EvidenceAnalyzer | None = None,
    ) -> None:
        self.sarvam = sarvam or get_sarvam_service()
        self.tools = tools or get_tool_registry()
        self.planner = planner or ResearchPlanner(self.sarvam)
        self.extractor = extractor or EvidenceExtractor()
        self.analyzer = analyzer or EvidenceAnalyzer(self.sarvam)
        self.bus = get_progress_bus()

    async def run_session(self, session_id: UUID, resume: bool = False) -> dict[str, Any]:
        """Run or resume an autonomous research session within configured bounds."""
        settings = get_settings()
        factory = get_session_factory()
        start_time = time.monotonic()

        async with factory() as db:
            session = (
                await db.execute(select(ResearchSession).where(ResearchSession.id == session_id))
            ).scalar_one_or_none()
            if session is None:
                raise ValueError(f"ResearchSession {session_id} not found.")

            session.status = "running"
            await db.commit()
            self.bus.publish(str(session_id), "started", {"resume": resume})

            try:
                # Ensure research plan exists
                questions = list(
                    (
                        await db.execute(
                            select(ResearchQuestion).where(ResearchQuestion.session_id == session_id)
                        )
                    ).scalars().all()
                )
                if not questions:
                    self.bus.publish(str(session_id), "planning", {"message": "Decomposing problem and creating plan"})
                    await self.planner.create_plan(db, session)
                    questions = list(
                        (
                            await db.execute(
                                select(ResearchQuestion).where(ResearchQuestion.session_id == session_id)
                            )
                        ).scalars().all()
                    )

                # Load latest checkpoint if resuming
                visited_queries: set[str] = set()
                source_counts: dict[str, int] = {}
                start_iter = 0
                compact_summary = ""

                if resume:
                    ckpt = (
                        await db.execute(
                            select(ResearchCheckpoint)
                            .where(ResearchCheckpoint.session_id == session_id)
                            .order_by(ResearchCheckpoint.iteration.desc())
                            .limit(1)
                        )
                    ).scalar_one_or_none()
                    if ckpt:
                        start_iter = ckpt.iteration + 1
                        visited_queries = set(ckpt.visited_urls_json or [])
                        source_counts = dict(ckpt.source_counts_json or {})
                        compact_summary = ckpt.state_summary

                cfg = session.config_json or {}
                max_iters = min(
                    int(cfg.get("max_iterations", settings.research_max_iterations)),
                    settings.research_max_iterations * 2,
                )
                max_seconds = min(
                    int(cfg.get("max_execution_seconds", settings.research_max_execution_seconds)),
                    settings.research_max_execution_seconds * 2,
                )
                per_source_limit = settings.research_per_source_limit

                for iteration in range(start_iter, max_iters):
                    await db.refresh(session)
                    if session.status in ("paused", "cancelled"):
                        self.bus.publish(str(session_id), session.status, {"iteration": iteration})
                        return {"status": session.status, "iteration": iteration}

                    if (time.monotonic() - start_time) > max_seconds:
                        logger.info("Session %s reached max execution time (%ds).", session_id, max_seconds)
                        break

                    ev_count = len(
                        (
                            await db.execute(
                                select(EvidenceRecord.id).where(EvidenceRecord.session_id == session_id)
                            )
                        ).all()
                    )

                    decision = await self._decide_next_action(
                        session=session,
                        questions=questions,
                        evidence_count=ev_count,
                        compact_summary=compact_summary,
                        visited_queries=visited_queries,
                        source_counts=source_counts,
                    )

                    if decision.action == "finish" or not decision.tool_name:
                        logger.info("Agent decided to finish at iteration %d: %s", iteration, decision.reasoning)
                        break

                    # Duplicate & per-source guard
                    action_sig = f"{decision.tool_name}:{json.dumps(decision.tool_args, sort_keys=True)}"
                    if action_sig in visited_queries:
                        compact_summary += f"\n[Iter {iteration}] Skipped duplicate action {decision.tool_name}."
                        continue

                    src_key = str(decision.tool_args.get("source", decision.tool_name))
                    if source_counts.get(src_key, 0) >= per_source_limit:
                        compact_summary += f"\n[Iter {iteration}] Per-source limit reached for {src_key}."
                        continue

                    visited_queries.add(action_sig)
                    source_counts[src_key] = source_counts.get(src_key, 0) + 1

                    self.bus.publish(
                        str(session_id),
                        "tool_call",
                        {"iteration": iteration, "tool": decision.tool_name, "args": decision.tool_args},
                    )
                    tool_out = await self.tools.execute(decision.tool_name, decision.tool_args)

                    q_id = None
                    if decision.question_index is not None and 0 <= decision.question_index < len(questions):
                        q_id = questions[decision.question_index].id

                    new_evidence = []
                    if tool_out.ok:
                        new_evidence = await self.extractor.extract_from_tool_output(
                            db, session_id, decision.tool_name, tool_out.data, question_id=q_id
                        )

                    compact_summary = (
                        f"{compact_summary}\n[Iter {iteration}] {decision.tool_name} "
                        f"ok={tool_out.ok} new_evidence={len(new_evidence)}"
                    )[-3000:]

                    db.add(
                        AgentExecution(
                            session_id=session_id,
                            agent_name="AutonomousResearcher",
                            step_name=f"tool:{decision.tool_name}",
                            status="completed" if tool_out.ok else "failed",
                            model_used=self.sarvam.model or None,
                            input_summary=decision.tool_args,
                            output_summary={"new_evidence": len(new_evidence), "ok": tool_out.ok},
                            error_message=tool_out.error,
                            duration_ms=tool_out.duration_ms,
                            completed_at=datetime.now(timezone.utc),
                        )
                    )
                    db.add(
                        ResearchCheckpoint(
                            session_id=session_id,
                            iteration=iteration,
                            status="running",
                            state_summary=compact_summary,
                            compact_context_json={"evidence_count": ev_count + len(new_evidence)},
                            visited_urls_json=sorted(visited_queries),
                            source_counts_json=source_counts,
                        )
                    )
                    await db.commit()

                self.bus.publish(str(session_id), "synthesizing", {"message": "Analyzing and verifying evidence"})
                findings = await self.analyzer.analyze_and_synthesize(db, session)
                session.status = "completed"
                await db.commit()
                self.bus.publish(str(session_id), "completed", {"findings_count": len(findings)})
                return {"status": "completed", "findings_count": len(findings)}

            except Exception as exc:
                logger.exception("Autonomous research session %s failed", session_id)
                session.status = "failed"
                await db.commit()
                self.bus.publish(str(session_id), "failed", {"error": f"{type(exc).__name__}: {exc}"})
                return {"status": "failed", "error": f"{type(exc).__name__}: {exc}"}

    async def _decide_next_action(
        self,
        session: ResearchSession,
        questions: list[ResearchQuestion],
        evidence_count: int,
        compact_summary: str,
        visited_queries: set[str],
        source_counts: dict[str, int],
    ) -> ToolDecision:
        """Ask Sarvam AI to pick the next bounded tool call or finish."""
        tool_catalog = [
            {"name": s["name"], "description": s["description"]}
            for s in self.tools.list_specs()
        ]
        q_list = [{"index": idx, "question": q.question_text} for idx, q in enumerate(questions)]
        return await self.sarvam.chat_structured(
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are an autonomous research agent. Choose the single best next tool call "
                        "to gather evidence for open questions, or choose action='finish' if sufficient "
                        "evidence is collected. Never repeat an action already in visited_actions."
                    ),
                },
                {
                    "role": "user",
                    "content": json.dumps(
                        {
                            "problem": session.problem_statement[:800],
                            "questions": q_list,
                            "evidence_collected": evidence_count,
                            "source_counts": source_counts,
                            "visited_actions_count": len(visited_queries),
                            "recent_history": compact_summary[-1200:],
                            "available_tools": tool_catalog,
                        }
                    ),
                },
            ],
            response_model=ToolDecision,
            max_tokens=600,
        )
