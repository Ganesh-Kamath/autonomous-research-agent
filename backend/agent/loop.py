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
from backend.ai.sarvam import SarvamOutputValidationError, SarvamService, get_sarvam_service
from backend.config import get_settings
from backend.database import get_session_factory
from backend.models.research import (
    AgentExecution,
    EvidenceRecord,
    ResearchCheckpoint,
    ResearchQuestion,
    ResearchSession,
    ResearchTask,
)
from backend.tools.base import ToolOutput
from backend.tools.registry import ToolRegistry, get_tool_registry

logger = logging.getLogger(__name__)

_TOOL_SOURCE_MAP: dict[str, str] = {
    "investigate_github": "github",
    "investigate_github_deep": "github",
    "search_academic_papers": "google_scholar",
    "search_arxiv_papers": "google_scholar",
    "search_datasets": "kaggle",
    "inspect_video": "youtube",
}

_TOOL_EXAMPLES: dict[str, dict[str, Any]] = {
    "web_search": {"query": "topic keywords", "source": "google", "limit": 8},
    "extract_page": {"url": "https://example.com/article", "max_chars": 12000},
    "extract_links": {"url": "https://example.com", "limit": 20},
    "investigate_github": {"repository": "owner/repo"},
    "investigate_github_deep": {"repository": "owner/repo"},
    "search_academic_papers": {"query": "topic keywords", "limit": 6},
    "search_arxiv_papers": {"query": "topic keywords", "limit": 6},
    "search_datasets": {"query": "dataset keywords", "limit": 6},
    "inspect_video": {"video_url": "https://www.youtube.com/watch?v=..."},
    "read_pdf": {"url_or_path": "https://arxiv.org/pdf/...", "max_pages": 10},
}


class ToolDecision(BaseModel):
    """Structured next-action decision from Sarvam AI during the research loop."""

    action: Literal["call_tool", "finish"]
    tool_name: str | None = None
    tool_args: dict[str, Any] = Field(default_factory=dict)
    question_index: int | None = None
    followup_question: str | None = None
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
                if event["event"] in ("completed", "partial", "failed", "cancelled", "paused"):
                    break
        finally:
            if queue in self._subscribers.get(session_id, []):
                self._subscribers[session_id].remove(queue)


_progress_bus = ResearchProgressBus()


def get_progress_bus() -> ResearchProgressBus:
    return _progress_bus


def _compact_tool_catalog(
    specs: list[dict[str, Any]],
    allowed_sources: set[str] | None = None,
) -> list[dict[str, Any]]:
    """Build a compact, schema-accurate tool catalog for Sarvam decisions."""
    catalog: list[dict[str, Any]] = []
    for spec in specs:
        name = spec.get("name", "")
        mapped_source = _TOOL_SOURCE_MAP.get(name)
        if allowed_sources and mapped_source and mapped_source not in allowed_sources:
            continue

        raw_schema = spec.get("input_schema") or {}
        props = raw_schema.get("properties") or {}
        required = set(raw_schema.get("required") or [])
        compact_params: dict[str, Any] = {}
        for pname, pinfo in props.items():
            param_desc: dict[str, Any] = {"required": pname in required}
            if "type" in pinfo:
                param_desc["type"] = pinfo["type"]
            if "enum" in pinfo:
                vals = pinfo["enum"]
                if name == "web_search" and pname == "source" and allowed_sources:
                    vals = [v for v in vals if v in allowed_sources]
                param_desc["enum"] = vals
            if "default" in pinfo:
                param_desc["default"] = pinfo["default"]
            compact_params[pname] = param_desc

        entry: dict[str, Any] = {
            "name": name,
            "description": spec.get("description", ""),
            "parameters": compact_params,
        }
        if name in _TOOL_EXAMPLES:
            ex = dict(_TOOL_EXAMPLES[name])
            if name == "web_search" and allowed_sources:
                ex["source"] = sorted(allowed_sources)[0]
            entry["example"] = ex
        catalog.append(entry)
    return catalog


def _build_observation_digest(
    tool_name: str,
    tool_args: dict[str, Any],
    tool_out: ToolOutput,
    new_evidence: list[EvidenceRecord],
) -> dict[str, Any]:
    """Construct a bounded observation digest from a tool execution."""
    data = tool_out.data if isinstance(tool_out.data, dict) else {}
    items = data.get("items") if isinstance(data.get("items"), list) else []
    links = data.get("links") if isinstance(data.get("links"), list) else []

    top_results: list[dict[str, str]] = []
    for item in items[:3]:
        if isinstance(item, dict):
            top_results.append(
                {
                    "title": str(item.get("title", ""))[:120],
                    "url": str(item.get("url", ""))[:300],
                    "snippet": str(item.get("snippet", ""))[:150],
                }
            )
    if not top_results and data.get("url") and data.get("title"):
        top_results.append(
            {
                "title": str(data.get("title", ""))[:120],
                "url": str(data.get("url", ""))[:300],
                "snippet": str(data.get("description", data.get("content", "")))[:150],
            }
        )

    discovered_links: list[str] = []
    for lnk in links[:5]:
        if isinstance(lnk, dict) and lnk.get("url"):
            discovered_links.append(str(lnk["url"])[:300])
        elif isinstance(lnk, str):
            discovered_links.append(lnk[:300])
    for item in items[3:6]:
        if isinstance(item, dict) and item.get("url"):
            discovered_links.append(str(item["url"])[:300])

    result_count = len(items) if items else (len(links) if links else (1 if tool_out.ok and data else 0))
    metadata: dict[str, Any] = {}
    for k in ("stars", "language", "license", "total_pages", "pages_read", "observation_scope", "sampled_rows"):
        if k in data and data[k] is not None:
            metadata[k] = data[k]

    return {
        "tool": tool_name,
        "args": tool_args,
        "ok": tool_out.ok,
        "error": tool_out.error[:200] if tool_out.error else None,
        "result_count": result_count,
        "top_results": top_results,
        "evidence_ids": [str(ev.id) for ev in new_evidence[:5]],
        "discovered_links": discovered_links[:5],
        "metadata": metadata,
    }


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

            ev_count = 0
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

                tasks = list(
                    (
                        await db.execute(
                            select(ResearchTask).where(ResearchTask.session_id == session_id)
                        )
                    ).scalars().all()
                )
                for task in tasks:
                    if task.status == "pending":
                        task.status = "in_progress"
                await db.commit()

                # Load latest checkpoint if resuming
                visited_queries: set[str] = set()
                source_counts: dict[str, int] = {}
                failed_source_counts: dict[str, int] = {}
                recent_observations: list[dict[str, Any]] = []
                start_iter = 0
                compact_summary = ""
                followup_added = 0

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
                        ctx_json = ckpt.compact_context_json or {}
                        recent_observations = list(ctx_json.get("recent_observations") or [])
                        failed_source_counts = dict(ctx_json.get("failed_source_counts") or {})
                        followup_added = int(ctx_json.get("followup_added", 0))

                cfg = session.config_json or {}
                raw_sources = cfg.get("target_sources") or []
                auto_fallback = bool(cfg.get("auto_fallback_sources", False))
                allowed_sources: set[str] | None = (
                    {str(s) for s in raw_sources if s}
                    if isinstance(raw_sources, list) and raw_sources and not auto_fallback
                    else None
                )
                focus_areas = [str(f) for f in (cfg.get("focus_areas") or []) if f]
                max_followup_questions = int(cfg.get("max_followup_questions", 3))

                max_iters = min(
                    int(cfg.get("max_iterations", settings.research_max_iterations)),
                    settings.research_max_iterations * 2,
                )
                max_seconds = min(
                    int(cfg.get("max_execution_seconds", settings.research_max_execution_seconds)),
                    settings.research_max_execution_seconds * 2,
                )
                per_source_limit = settings.research_per_source_limit
                consecutive_skips = 0
                had_fatal_loop_error = False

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

                    # Controlled JSON repair retry on decision failure
                    try:
                        decision = await self._decide_next_action(
                            session=session,
                            questions=questions,
                            evidence_count=ev_count,
                            compact_summary=compact_summary,
                            visited_queries=visited_queries,
                            source_counts=source_counts,
                            failed_source_counts=failed_source_counts,
                            recent_observations=recent_observations,
                            allowed_sources=allowed_sources,
                            focus_areas=focus_areas,
                            per_source_limit=per_source_limit,
                            iteration=iteration,
                            max_iters=max_iters,
                        )
                    except SarvamOutputValidationError as exc:
                        logger.warning("Decision validation failed at iter %d, retrying once: %s", iteration, exc)
                        try:
                            decision = await self._decide_next_action(
                                session=session,
                                questions=questions,
                                evidence_count=ev_count,
                                compact_summary=compact_summary + "\n[System: previous JSON was invalid; return valid ToolDecision JSON]",
                                visited_queries=visited_queries,
                                source_counts=source_counts,
                                failed_source_counts=failed_source_counts,
                                recent_observations=recent_observations,
                                allowed_sources=allowed_sources,
                                focus_areas=focus_areas,
                                per_source_limit=per_source_limit,
                                iteration=iteration,
                                max_iters=max_iters,
                            )
                        except SarvamOutputValidationError:
                            had_fatal_loop_error = True
                            break

                    # Limited dynamic follow-up question support (max 3 per session by default)
                    if (
                        decision.followup_question
                        and followup_added < max_followup_questions
                        and not any(q.question_text.lower() == decision.followup_question.strip().lower() for q in questions)
                    ):
                        new_q = ResearchQuestion(
                            session_id=session_id,
                            question_text=decision.followup_question.strip(),
                            status="open",
                        )
                        db.add(new_q)
                        await db.flush()
                        questions.append(new_q)
                        followup_added += 1

                    if decision.action == "finish" or not decision.tool_name:
                        logger.info("Agent decided to finish at iteration %d: %s", iteration, decision.reasoning)
                        break

                    # Enforce user-selected target_sources
                    src_key = str(
                        decision.tool_args.get("source")
                        or _TOOL_SOURCE_MAP.get(decision.tool_name)
                        or decision.tool_name
                    )
                    if allowed_sources and (
                        decision.tool_name == "web_search" or decision.tool_name in _TOOL_SOURCE_MAP
                    ):
                        if src_key not in allowed_sources:
                            msg = f"Source '{src_key}' is not in user-selected target_sources {sorted(allowed_sources)}."
                            recent_observations = (recent_observations + [{"tool": decision.tool_name, "ok": False, "error": msg}])[-5:]
                            consecutive_skips += 1
                            if consecutive_skips >= 3:
                                break
                            continue

                    # Duplicate & per-source & failing-source guards
                    action_sig = f"{decision.tool_name}:{json.dumps(decision.tool_args, sort_keys=True)}"
                    if action_sig in visited_queries:
                        recent_observations = (
                            recent_observations + [{"tool": decision.tool_name, "args": decision.tool_args, "ok": False, "error": "Duplicate action skipped; choose a new query or source."}]
                        )[-5:]
                        consecutive_skips += 1
                        if consecutive_skips >= 3:
                            break
                        continue

                    if source_counts.get(src_key, 0) >= per_source_limit:
                        recent_observations = (
                            recent_observations + [{"tool": decision.tool_name, "ok": False, "error": f"Per-source limit ({per_source_limit}) reached for {src_key}; pick another source."}]
                        )[-5:]
                        consecutive_skips += 1
                        if consecutive_skips >= 3:
                            break
                        continue

                    if failed_source_counts.get(src_key, 0) >= 2:
                        recent_observations = (
                            recent_observations + [{"tool": decision.tool_name, "ok": False, "error": f"Source {src_key} failed repeatedly; use another source."}]
                        )[-5:]
                        consecutive_skips += 1
                        if consecutive_skips >= 3:
                            break
                        continue

                    consecutive_skips = 0
                    visited_queries.add(action_sig)
                    source_counts[src_key] = source_counts.get(src_key, 0) + 1

                    q_id = None
                    if decision.question_index is not None and 0 <= decision.question_index < len(questions):
                        target_q = questions[decision.question_index]
                        q_id = target_q.id
                        if target_q.status == "open":
                            target_q.status = "in_progress"

                    self.bus.publish(
                        str(session_id),
                        "tool_call",
                        {"iteration": iteration, "tool": decision.tool_name, "args": decision.tool_args},
                    )
                    tool_out = await self.tools.execute(decision.tool_name, decision.tool_args)

                    if not tool_out.ok or (isinstance(tool_out.data, dict) and tool_out.data.get("ok") is False):
                        failed_source_counts[src_key] = failed_source_counts.get(src_key, 0) + 1

                    new_evidence: list[EvidenceRecord] = []
                    if tool_out.ok:
                        new_evidence = await self.extractor.extract_from_tool_output(
                            db, session_id, decision.tool_name, tool_out.data, question_id=q_id
                        )

                    digest = _build_observation_digest(decision.tool_name, decision.tool_args, tool_out, new_evidence)
                    recent_observations = (recent_observations + [digest])[-5:]
                    compact_summary = (
                        f"{compact_summary}\n[Iter {iteration}] {decision.tool_name} "
                        f"ok={tool_out.ok} new_evidence={len(new_evidence)}"
                    )[-3000:]

                    raw_usage = getattr(self.sarvam, "last_usage", None)
                    db.add(
                        AgentExecution(
                            session_id=session_id,
                            agent_name="AutonomousResearcher",
                            step_name=f"tool:{decision.tool_name}",
                            status="completed" if tool_out.ok else "failed",
                            model_used=self.sarvam.model or None,
                            input_summary=decision.tool_args,
                            output_summary={"new_evidence": len(new_evidence), "ok": tool_out.ok, "result_count": digest["result_count"]},
                            error_message=tool_out.error,
                            duration_ms=tool_out.duration_ms,
                            token_usage=dict(raw_usage) if isinstance(raw_usage, dict) else {},
                            completed_at=datetime.now(timezone.utc),
                        )
                    )
                    db.add(
                        ResearchCheckpoint(
                            session_id=session_id,
                            iteration=iteration,
                            status="running",
                            state_summary=compact_summary,
                            compact_context_json={
                                "evidence_count": ev_count + len(new_evidence),
                                "recent_observations": recent_observations,
                                "failed_source_counts": failed_source_counts,
                                "followup_added": followup_added,
                            },
                            visited_urls_json=sorted(visited_queries),
                            source_counts_json=source_counts,
                        )
                    )
                    await db.commit()

                self.bus.publish(str(session_id), "synthesizing", {"message": "Analyzing and verifying evidence"})
                findings = await self.analyzer.analyze_and_synthesize(db, session)
                final_status = "partial" if had_fatal_loop_error else "completed"
                session.status = final_status
                await db.commit()
                self.bus.publish(str(session_id), final_status, {"findings_count": len(findings)})
                return {"status": final_status, "findings_count": len(findings)}

            except Exception as exc:
                logger.exception("Autonomous research session %s failed", session_id)
                await db.rollback()
                # Partial evidence synthesis if we collected evidence before failing
                ev_rows = (
                    await db.execute(select(EvidenceRecord.id).where(EvidenceRecord.session_id == session_id))
                ).all()
                if ev_rows:
                    try:
                        findings = await self.analyzer.analyze_and_synthesize(db, session)
                        session.status = "partial"
                        await db.commit()
                        self.bus.publish(
                            str(session_id),
                            "partial",
                            {"findings_count": len(findings), "error": f"{type(exc).__name__}: {exc}"},
                        )
                        return {"status": "partial", "findings_count": len(findings), "error": f"{type(exc).__name__}: {exc}"}
                    except Exception:
                        logger.exception("Partial synthesis also failed for session %s", session_id)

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
        failed_source_counts: dict[str, int] | None = None,
        recent_observations: list[dict[str, Any]] | None = None,
        allowed_sources: set[str] | None = None,
        focus_areas: list[str] | None = None,
        per_source_limit: int = 4,
        iteration: int = 0,
        max_iters: int = 8,
    ) -> ToolDecision:
        """Ask Sarvam AI to pick the next bounded tool call or finish."""
        tool_catalog = _compact_tool_catalog(self.tools.list_specs(), allowed_sources=allowed_sources)
        q_list = [
            {
                "index": idx,
                "question": q.question_text,
                "status": q.status,
            }
            for idx, q in enumerate(questions)
        ]
        exhausted_sources = [
            s for s, cnt in source_counts.items() if cnt >= per_source_limit
        ] + [
            s for s, fcnt in (failed_source_counts or {}).items() if fcnt >= 2
        ]
        return await self.sarvam.chat_structured(
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are an autonomous research agent. Choose the single best next tool call "
                        "using the exact parameter names from available_tools, or choose action='finish' "
                        "if sufficient evidence has been collected across open questions. "
                        "Never repeat an action in recent_visited_actions, never use exhausted_sources, "
                        "and respect allowed_sources if specified. You may optionally propose one "
                        "followup_question only when observations reveal an important new gap."
                    ),
                },
                {
                    "role": "user",
                    "content": json.dumps(
                        {
                            "problem": session.problem_statement[:800],
                            "iteration": f"{iteration + 1}/{max_iters}",
                            "focus_areas": focus_areas or [],
                            "allowed_sources": sorted(allowed_sources) if allowed_sources else "all",
                            "questions": q_list,
                            "evidence_collected": evidence_count,
                            "source_counts": source_counts,
                            "per_source_limit": per_source_limit,
                            "exhausted_sources": sorted(set(exhausted_sources)),
                            "recent_visited_actions": sorted(visited_queries)[-15:],
                            "recent_observations": (recent_observations or [])[-5:],
                            "recent_history": compact_summary[-1000:],
                            "available_tools": tool_catalog,
                        },
                        ensure_ascii=False,
                    ),
                },
            ],
            response_model=ToolDecision,
            max_tokens=900,
        )
