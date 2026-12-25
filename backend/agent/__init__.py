"""Core autonomous research agent orchestration foundation."""

import logging
from datetime import datetime, timezone

from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from backend.ai.sarvam import SarvamConfigurationError, SarvamService, get_sarvam_service
from backend.models.research import AgentExecution, ResearchQuestion, ResearchSession
from backend.tools.registry import ToolRegistry, get_tool_registry

from backend.agent.analyzer import EvidenceAnalyzer, EvidenceExtractor, compute_transparent_confidence
from backend.agent.loop import AutonomousResearchRunner, get_progress_bus
from backend.agent.manager import ResearchTaskManager, get_task_manager
from backend.agent.planner import ResearchPlanner

logger = logging.getLogger(__name__)


class DecomposedQuestionsPlan(BaseModel):
    """Structured output schema for Sarvam problem decomposition."""

    questions: list[str] = Field(..., min_length=1, max_length=8)


class ResearchAgentEngine:
    """Coordinates Sarvam AI reasoning with the bounded ToolRegistry."""

    def __init__(
        self,
        sarvam: SarvamService | None = None,
        tools: ToolRegistry | None = None,
    ) -> None:
        self.sarvam = sarvam or get_sarvam_service()
        self.tools = tools or get_tool_registry()

    async def decompose_problem(
        self,
        db: AsyncSession,
        session: ResearchSession,
    ) -> list[ResearchQuestion]:
        """Use Sarvam AI to decompose a session's problem statement into research questions."""
        execution = AgentExecution(
            session_id=session.id,
            agent_name="ResearchPlanner",
            step_name="decompose_problem",
            status="started",
            model_used=self.sarvam.model or None,
            input_summary={"problem_statement_len": len(session.problem_statement)},
        )
        db.add(execution)
        await db.flush()

        try:
            plan = await self.sarvam.chat_structured(
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "You are a senior research strategist. Decompose the problem statement "
                            "into 3 to 6 concrete, verifiable research questions."
                        ),
                    },
                    {"role": "user", "content": session.problem_statement},
                ],
                response_model=DecomposedQuestionsPlan,
            )
            created: list[ResearchQuestion] = []
            for q_text in plan.questions:
                q = ResearchQuestion(
                    session_id=session.id,
                    question_text=q_text.strip(),
                    status="open",
                )
                db.add(q)
                created.append(q)

            execution.status = "completed"
            execution.output_summary = {"question_count": len(created)}
            execution.completed_at = datetime.now(timezone.utc)
            await db.flush()
            return created
        except SarvamConfigurationError as exc:
            execution.status = "skipped_unconfigured"
            execution.error_message = str(exc)
            execution.completed_at = datetime.now(timezone.utc)
            await db.flush()
            logger.warning("Skipping problem decomposition: %s", exc)
            return []
        except Exception as exc:
            execution.status = "failed"
            execution.error_message = f"{type(exc).__name__}: {exc}"
            execution.completed_at = datetime.now(timezone.utc)
            await db.flush()
            logger.exception("Problem decomposition failed")
            return []
