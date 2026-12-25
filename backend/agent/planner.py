"""Autonomous problem understanding, track decomposition, and research planning."""

import logging
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.ai.sarvam import SarvamService, get_sarvam_service
from backend.models.research import AgentExecution, ResearchQuestion, ResearchSession, ResearchTask

logger = logging.getLogger(__name__)


class ProblemUnderstanding(BaseModel):
    """Step 1: Structured understanding of the problem statement."""

    domain: str
    objectives: list[str] = Field(..., min_length=1, max_length=6)
    missing_information: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    needed_evidence: list[str] = Field(default_factory=list)


class PlannedQuestion(BaseModel):
    """Step 3: Specific, prioritised question with target sources."""

    question_text: str
    target_sources: list[
        Literal["google", "reddit", "github", "youtube", "linkedin", "google_scholar", "kaggle"]
    ] = Field(..., min_length=1, max_length=4)
    evidence_needed: str
    priority: int = Field(default=5, ge=1, le=10)
    effort_estimate: Literal["low", "medium", "high"] = "medium"


class ResearchTrackPlan(BaseModel):
    """Step 2: Problem-adapted research track."""

    track_name: str
    task_type: str = "general"
    rationale: str
    questions: list[PlannedQuestion] = Field(..., min_length=1, max_length=4)


class FullResearchPlan(BaseModel):
    """Combined Step 1-3 plan produced by Sarvam AI."""

    understanding: ProblemUnderstanding
    tracks: list[ResearchTrackPlan] = Field(..., min_length=1, max_length=6)


class ResearchPlanner:
    """Generates and persists a multi-track research plan for a session."""

    def __init__(self, sarvam: SarvamService | None = None) -> None:
        self.sarvam = sarvam or get_sarvam_service()

    async def create_plan(self, db: AsyncSession, session: ResearchSession) -> FullResearchPlan:
        """Execute Steps 1-3 via Sarvam AI and persist ResearchTask & ResearchQuestion rows."""
        execution = AgentExecution(
            session_id=session.id,
            agent_name="ResearchPlanner",
            step_name="create_research_plan",
            status="started",
            model_used=self.sarvam.model or None,
            input_summary={"problem_statement_len": len(session.problem_statement)},
        )
        db.add(execution)
        await db.flush()

        cfg = dict(session.config_json or {})
        raw_sources = cfg.get("target_sources") or []
        allowed_sources = [str(s) for s in raw_sources if s] if isinstance(raw_sources, list) else []
        focus_areas = [str(f) for f in (cfg.get("focus_areas") or []) if f]

        allowed_list_str = (
            ", ".join(allowed_sources)
            if allowed_sources
            else "google, reddit, github, youtube, linkedin, google_scholar, kaggle"
        )
        focus_str = ", ".join(focus_areas) if focus_areas else "general balanced coverage"

        try:
            plan = await self.sarvam.chat_structured(
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "You are an autonomous Deep Research Strategist. "
                            "1) Understand the problem domain, objectives, missing info, assumptions, and needed evidence. "
                            "2) Decompose into adaptive research tracks aligned with the user's focus areas "
                            "(such as user pain points, competitor/market analysis, technical feasibility, open-source "
                            "implementations, academic research, datasets, or risks). "
                            f"3) For each track, create prioritised questions and select ONLY from these authorised sources: [{allowed_list_str}]. "
                            "Do not include sources outside that list."
                        ),
                    },
                    {
                        "role": "user",
                        "content": (
                            f"Problem Statement:\n{session.problem_statement}\n\n"
                            f"Focus Areas: {focus_str}\n"
                            f"Allowed Sources: [{allowed_list_str}]"
                        ),
                    },
                ],
                response_model=FullResearchPlan,
                max_tokens=2200,
            )

            allowed_set = set(allowed_sources)
            for track in plan.tracks:
                if allowed_set:
                    for pq in track.questions:
                        filtered = [s for s in pq.target_sources if s in allowed_set]
                        pq.target_sources = filtered if filtered else allowed_sources[:2]  # type: ignore[assignment]

                task = ResearchTask(
                    session_id=session.id,
                    title=track.track_name[:255],
                    description=track.rationale,
                    task_type=track.task_type[:64],
                    status="pending",
                    priority=min((q.priority for q in track.questions), default=5),
                    assigned_agent="AutonomousResearcher",
                )
                db.add(task)
                await db.flush()

                for pq in track.questions:
                    q = ResearchQuestion(
                        session_id=session.id,
                        task_id=task.id,
                        question_text=pq.question_text,
                        status="open",
                    )
                    db.add(q)

            cfg["research_plan"] = plan.model_dump()
            session.config_json = cfg

            execution.status = "completed"
            raw_usage = getattr(self.sarvam, "last_usage", None)
            execution.token_usage = dict(raw_usage) if isinstance(raw_usage, dict) else {}
            execution.output_summary = {
                "track_count": len(plan.tracks),
                "question_count": sum(len(t.questions) for t in plan.tracks),
            }
            execution.completed_at = datetime.now(timezone.utc)
            await db.commit()
            return plan
        except Exception as exc:
            execution.status = "failed"
            execution.error_message = f"{type(exc).__name__}: {exc}"
            execution.completed_at = datetime.now(timezone.utc)
            await db.commit()
            raise
