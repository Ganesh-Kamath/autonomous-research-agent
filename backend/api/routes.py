"""FastAPI routes for health, status, sources, browser setup/check, and research sessions."""

from typing import Any
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.agent import ResearchAgentEngine
from backend.agent.loop import get_progress_bus
from backend.agent.manager import get_task_manager
from backend.agent.planner import ResearchPlanner
from backend.ai.sarvam import SarvamConfigurationError, get_sarvam_service
from backend.browser.manager import get_browser_manager
from backend.config import get_settings
from backend.database import check_db_health, get_db
from backend.handoffs import HandoffGenerator, TargetAgent
from backend.models.research import (
    AgentExecution,
    BrowserAccessStatus,
    EvidenceRecord,
    HandoffPackage,
    ResearchCheckpoint,
    ResearchFinding,
    ResearchQuestion,
    ResearchReport,
    ResearchSession,
    ResearchTask,
)
from backend.reports.generator import ReportGenerator
from backend.schemas.api import (
    BrowserCheckRequest,
    BrowserSetupRequest,
    HealthResponse,
    ResearchSessionCreate,
    ResearchSessionResponse,
    StatusResponse,
)
from backend.sources.registry import get_source_registry
from backend.tools.registry import get_tool_registry

router = APIRouter()


@router.get("/health", response_model=HealthResponse, tags=["system"])
async def health_check() -> HealthResponse:
    """Liveness and database connectivity check."""
    settings = get_settings()
    db_health = await check_db_health()
    return HealthResponse(
        status="ok" if db_health["ok"] else "degraded",
        app_name=settings.app_name,
        db_mode=db_health["mode"],
        db_ok=db_health["ok"],
        db_detail=db_health["detail"],
    )


@router.get("/api/status", response_model=StatusResponse, tags=["system"])
async def system_status(db: AsyncSession = Depends(get_db)) -> StatusResponse:
    """Detailed runtime status of DB, Sarvam AI, browser profile, sources, tools, and DB counts."""
    from sqlalchemy import func

    settings = get_settings()
    db_health = await check_db_health()
    sarvam = get_sarvam_service()
    browser = get_browser_manager()
    sources = get_source_registry()
    tools = get_tool_registry()

    stats = {
        "total_sessions": 0,
        "completed_sessions": 0,
        "active_sessions": 0,
        "total_reports": 0,
        "total_findings": 0,
        "total_evidence": 0,
    }
    if db_health["ok"]:
        try:
            stats["total_sessions"] = int((await db.execute(select(func.count(ResearchSession.id)))).scalar() or 0)
            stats["completed_sessions"] = int(
                (
                    await db.execute(
                        select(func.count(ResearchSession.id)).where(ResearchSession.status == "completed")
                    )
                ).scalar()
                or 0
            )
            stats["active_sessions"] = int(
                (
                    await db.execute(
                        select(func.count(ResearchSession.id)).where(
                            ResearchSession.status.in_(["running", "started", "paused", "interrupted"])
                        )
                    )
                ).scalar()
                or 0
            )
            stats["total_reports"] = int((await db.execute(select(func.count(ResearchReport.id)))).scalar() or 0)
            stats["total_findings"] = int((await db.execute(select(func.count(ResearchFinding.id)))).scalar() or 0)
            stats["total_evidence"] = int((await db.execute(select(func.count(EvidenceRecord.id)))).scalar() or 0)
        except Exception:
            pass

    return StatusResponse(
        app_name=settings.app_name,
        environment=settings.app_env,
        database=db_health,
        sarvam=sarvam.status_summary(),
        browser=browser.get_profile_status(),
        registered_sources=sources.list_keys(),
        registered_tools=tools.list_names(),
        stats=stats,
    )


@router.get("/api/sources", tags=["sources"])
async def list_sources() -> dict[str, Any]:
    """List all seven authorised research source adapters."""
    registry = get_source_registry()
    return {"sources": registry.list_descriptors(), "count": len(registry.list_keys())}


@router.get("/api/browser/status", tags=["browser"])
async def browser_status(db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """Return isolated browser profile status and last known per-source access statuses."""
    browser = get_browser_manager()
    rows = (await db.execute(select(BrowserAccessStatus))).scalars().all()
    return {
        "profile": browser.get_profile_status(),
        "sources": [
            {
                "source_key": row.source_key,
                "status": row.status,
                "is_authenticated": row.is_authenticated,
                "last_checked_at": row.last_checked_at.isoformat() if row.last_checked_at else None,
                "detail": row.detail,
            }
            for row in rows
        ],
    }


@router.post("/api/browser/setup", tags=["browser"])
async def browser_setup(payload: BrowserSetupRequest | None = None) -> dict[str, Any]:
    """Launch a visible isolated Chromium window for manual login to authorised sources."""
    browser = get_browser_manager()
    urls = payload.urls if payload else None
    source_key = payload.source_key if payload else None
    try:
        return await browser.launch_setup_session(urls=urls, source_key=source_key)
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Failed to launch browser setup session: {type(exc).__name__}: {exc}",
        ) from exc


@router.post("/api/browser/check", tags=["browser"])
async def browser_check(
    payload: BrowserCheckRequest | None = None,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Verify source accessibility & authentication in headless mode and persist status."""
    browser = get_browser_manager()
    registry = get_source_registry()
    req = payload or BrowserCheckRequest()

    if req.sources:
        unknown = [s for s in req.sources if s.strip().lower() not in registry.list_keys()]
        if unknown:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Unknown source keys: {unknown}. Valid keys: {registry.list_keys()}",
            )

    if req.stop_setup_browser and browser.is_setup_mode:
        await browser.stop()

    reports = await registry.check_all(browser, source_keys=req.sources)
    for report in reports:
        existing = (
            await db.execute(
                select(BrowserAccessStatus).where(BrowserAccessStatus.source_key == report.source_key)
            )
        ).scalar_one_or_none()
        if existing is None:
            existing = BrowserAccessStatus(source_key=report.source_key)
            db.add(existing)
        existing.status = report.status
        existing.is_authenticated = report.is_authenticated
        existing.last_checked_at = report.checked_at
        existing.detail = report.detail

    await db.commit()
    return {
        "checked_count": len(reports),
        "results": [r.model_dump(mode="json") for r in reports],
    }


@router.get("/api/research/sessions", response_model=list[ResearchSessionResponse], tags=["research"])
async def list_research_sessions(
    limit: int = 20,
    db: AsyncSession = Depends(get_db),
) -> list[ResearchSession]:
    """List research sessions ordered by most recently created."""
    bounded_limit = max(1, min(limit, 100))
    stmt = select(ResearchSession).order_by(ResearchSession.created_at.desc()).limit(bounded_limit)
    rows = (await db.execute(stmt)).scalars().all()
    return list(rows)


@router.post(
    "/api/research/sessions",
    response_model=ResearchSessionResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["research"],
)
async def create_research_session(
    payload: ResearchSessionCreate,
    db: AsyncSession = Depends(get_db),
) -> ResearchSession:
    """Create a new research session and optionally decompose initial questions via Sarvam."""
    session = ResearchSession(
        title=payload.title.strip(),
        problem_statement=payload.problem_statement.strip(),
        status="created",
        config_json=payload.config_json,
        handoff_metadata=payload.handoff_metadata,
    )
    db.add(session)
    await db.flush()

    if payload.decompose_questions:
        engine = ResearchAgentEngine()
        await engine.decompose_problem(db, session)

    await db.commit()
    await db.refresh(session)
    return session


class ResearchTaskCreate(BaseModel):
    title: str = Field(..., min_length=2, max_length=255)
    description: str = ""
    task_type: str = "general"
    priority: int = Field(default=5, ge=1, le=10)


class HandoffRequest(BaseModel):
    targets: list[TargetAgent] | None = None


async def _get_session_or_404(db: AsyncSession, session_id: UUID) -> ResearchSession:
    session = (
        await db.execute(select(ResearchSession).where(ResearchSession.id == session_id))
    ).scalar_one_or_none()
    if session is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Research session not found.")
    return session


@router.post("/api/research/sessions/{session_id}/tasks", status_code=status.HTTP_201_CREATED, tags=["research"])
async def create_research_task(
    session_id: UUID,
    payload: ResearchTaskCreate,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await _get_session_or_404(db, session_id)
    task = ResearchTask(
        session_id=session_id,
        title=payload.title.strip(),
        description=payload.description.strip(),
        task_type=payload.task_type,
        priority=payload.priority,
        status="pending",
    )
    db.add(task)
    await db.commit()
    await db.refresh(task)
    return {"id": str(task.id), "session_id": str(session_id), "title": task.title, "status": task.status}


@router.post("/api/research/sessions/{session_id}/start", status_code=status.HTTP_202_ACCEPTED, tags=["research"])
async def start_research_session(
    session_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await _get_session_or_404(db, session_id)
    state = await get_task_manager().start_session(session_id, resume=False)
    return {"session_id": str(session_id), "state": state}


@router.post("/api/research/sessions/{session_id}/pause", tags=["research"])
async def pause_research_session(
    session_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await _get_session_or_404(db, session_id)
    new_status = await get_task_manager().set_session_status(session_id, "paused")
    return {"session_id": str(session_id), "status": new_status}


@router.post("/api/research/sessions/{session_id}/resume", status_code=status.HTTP_202_ACCEPTED, tags=["research"])
async def resume_research_session(
    session_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await _get_session_or_404(db, session_id)
    state = await get_task_manager().start_session(session_id, resume=True)
    return {"session_id": str(session_id), "state": state}


@router.post("/api/research/sessions/{session_id}/cancel", tags=["research"])
async def cancel_research_session(
    session_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await _get_session_or_404(db, session_id)
    new_status = await get_task_manager().set_session_status(session_id, "cancelled")
    return {"session_id": str(session_id), "status": new_status}


@router.get("/api/research/sessions/{session_id}/status", tags=["research"])
async def get_research_session_status(
    session_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    session = await _get_session_or_404(db, session_id)
    latest_ckpt = (
        await db.execute(
            select(ResearchCheckpoint)
            .where(ResearchCheckpoint.session_id == session_id)
            .order_by(ResearchCheckpoint.iteration.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    ev_count = len((await db.execute(select(EvidenceRecord.id).where(EvidenceRecord.session_id == session_id))).all())
    finding_count = len((await db.execute(select(ResearchFinding.id).where(ResearchFinding.session_id == session_id))).all())
    return {
        "session_id": str(session.id),
        "status": session.status,
        "background_task_running": get_task_manager().is_running(session_id),
        "evidence_count": ev_count,
        "findings_count": finding_count,
        "latest_checkpoint": (
            {
                "iteration": latest_ckpt.iteration,
                "status": latest_ckpt.status,
                "created_at": latest_ckpt.created_at.isoformat(),
            }
            if latest_ckpt
            else None
        ),
    }


@router.get("/api/research/sessions/{session_id}/events", tags=["research"])
async def stream_research_events(session_id: UUID) -> StreamingResponse:
    """Server-Sent Events (SSE) stream of live research progress."""
    return StreamingResponse(
        get_progress_bus().subscribe(str(session_id)),
        media_type="text/event-stream",
    )


@router.post("/api/research/sessions/{session_id}/plan", tags=["research"])
async def generate_research_plan(
    session_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    session = await _get_session_or_404(db, session_id)
    planner = ResearchPlanner()
    try:
        plan = await planner.create_plan(db, session)
        return plan.model_dump()
    except SarvamConfigurationError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc)) from exc


@router.get("/api/research/sessions/{session_id}/plan", tags=["research"])
async def get_research_plan(
    session_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    session = await _get_session_or_404(db, session_id)
    tasks = list((await db.execute(select(ResearchTask).where(ResearchTask.session_id == session_id))).scalars().all())
    questions = list((await db.execute(select(ResearchQuestion).where(ResearchQuestion.session_id == session_id))).scalars().all())
    return {
        "session_id": str(session.id),
        "plan": (session.config_json or {}).get("research_plan"),
        "tasks": [{"id": str(t.id), "title": t.title, "type": t.task_type, "status": t.status} for t in tasks],
        "questions": [{"id": str(q.id), "question_text": q.question_text, "status": q.status} for q in questions],
    }


@router.get("/api/research/sessions/{session_id}/findings", tags=["research"])
async def get_research_findings(
    session_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await _get_session_or_404(db, session_id)
    rows = list((await db.execute(select(ResearchFinding).where(ResearchFinding.session_id == session_id))).scalars().all())
    return {
        "session_id": str(session_id),
        "count": len(rows),
        "findings": [
            {
                "id": str(f.id),
                "title": f.title,
                "summary": f.summary,
                "finding_type": f.finding_type,
                "confidence_score": f.confidence_score,
                "is_verified": f.is_verified,
                "confidence_factors": f.confidence_factors_json,
                "structured_data": f.structured_data,
            }
            for f in rows
        ],
    }


@router.get("/api/research/sessions/{session_id}/evidence", tags=["research"])
async def get_research_evidence(
    session_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await _get_session_or_404(db, session_id)
    rows = list((await db.execute(select(EvidenceRecord).where(EvidenceRecord.session_id == session_id))).scalars().all())
    return {
        "session_id": str(session_id),
        "count": len(rows),
        "evidence": [
            {
                "id": str(e.id),
                "url": e.url,
                "title": e.title,
                "source_platform": e.source_platform,
                "evidence_type": e.evidence_type,
                "reliability_score": e.reliability_score,
                "excerpt": e.excerpt,
                "captured_at": e.captured_at.isoformat(),
            }
            for e in rows
        ],
    }


@router.post("/api/research/sessions/{session_id}/reports", status_code=status.HTTP_201_CREATED, tags=["reports"])
async def generate_research_report(
    session_id: UUID,
    include_artifacts: bool = True,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    session = await _get_session_or_404(db, session_id)
    report = await ReportGenerator().generate_report(db, session, include_artifacts=include_artifacts)
    return {
        "id": str(report.id),
        "session_id": str(session_id),
        "title": report.title,
        "handoff_ready": report.handoff_ready,
        "created_at": report.created_at.isoformat(),
    }


@router.get("/api/research/sessions/{session_id}", tags=["research"])
async def get_research_session_detail(
    session_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Return full session details including tasks, questions, executions, and counts."""
    session = await _get_session_or_404(db, session_id)
    tasks = list((await db.execute(select(ResearchTask).where(ResearchTask.session_id == session_id))).scalars().all())
    questions = list((await db.execute(select(ResearchQuestion).where(ResearchQuestion.session_id == session_id))).scalars().all())
    executions = list(
        (
            await db.execute(
                select(AgentExecution)
                .where(AgentExecution.session_id == session_id)
                .order_by(AgentExecution.started_at.desc())
                .limit(25)
            )
        ).scalars().all()
    )
    return {
        "id": str(session.id),
        "title": session.title,
        "problem_statement": session.problem_statement,
        "status": session.status,
        "config_json": session.config_json,
        "handoff_metadata": session.handoff_metadata,
        "created_at": session.created_at.isoformat(),
        "updated_at": session.updated_at.isoformat(),
        "tasks": [{"id": str(t.id), "title": t.title, "task_type": t.task_type, "status": t.status, "priority": t.priority} for t in tasks],
        "questions": [{"id": str(q.id), "question_text": q.question_text, "status": q.status} for q in questions],
        "executions": [
            {
                "id": str(ex.id),
                "agent_name": ex.agent_name,
                "step_name": ex.step_name,
                "status": ex.status,
                "duration_ms": ex.duration_ms,
                "error_message": ex.error_message,
                "started_at": ex.started_at.isoformat(),
            }
            for ex in executions
        ],
    }


@router.get("/api/reports", tags=["reports"])
async def list_all_reports(
    limit: int = 50,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """List all generated research reports across sessions."""
    rows = list(
        (
            await db.execute(
                select(ResearchReport).order_by(ResearchReport.created_at.desc()).limit(max(1, min(limit, 100)))
            )
        ).scalars().all()
    )
    return {
        "count": len(rows),
        "reports": [
            {
                "id": str(r.id),
                "session_id": str(r.session_id),
                "title": r.title,
                "report_type": r.report_type,
                "handoff_ready": r.handoff_ready,
                "evidence_count": (r.structured_spec or {}).get("evidence_count", 0),
                "finding_count": (r.structured_spec or {}).get("finding_count", 0),
                "created_at": r.created_at.isoformat(),
            }
            for r in rows
        ],
    }


@router.get("/api/handoffs", tags=["handoffs"])
async def list_all_handoffs(
    limit: int = 50,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """List all generated inter-agent handoff packages across sessions."""
    rows = list(
        (
            await db.execute(
                select(HandoffPackage).order_by(HandoffPackage.created_at.desc()).limit(max(1, min(limit, 100)))
            )
        ).scalars().all()
    )
    return {
        "count": len(rows),
        "handoffs": [
            {
                "id": str(p.id),
                "session_id": str(p.session_id),
                "target_agent": p.target_agent,
                "schema_version": p.schema_version,
                "payload": p.payload_json,
                "created_at": p.created_at.isoformat(),
            }
            for p in rows
        ],
    }


@router.get("/api/settings", tags=["system"])
async def get_safe_settings() -> dict[str, Any]:
    """Return non-secret runtime settings for the Settings UI."""
    settings = get_settings()
    sarvam = get_sarvam_service()
    db_health = await check_db_health()
    return {
        "app_name": settings.app_name,
        "environment": settings.app_env,
        "sarvam": sarvam.status_summary(),
        "database": db_health,
        "browser": {
            "profile_dir": settings.browser_profile_dir,
            "headless": settings.browser_headless,
            "max_concurrent_tabs": settings.browser_max_concurrent_tabs,
            "navigation_timeout_ms": settings.browser_navigation_timeout_ms,
            "action_timeout_ms": settings.browser_action_timeout_ms,
        },
        "research_limits": {
            "max_iterations": settings.research_max_iterations,
            "max_execution_seconds": settings.research_max_execution_seconds,
            "per_source_limit": settings.research_per_source_limit,
            "default_tool_timeout_seconds": settings.default_tool_timeout_seconds,
            "experiment_timeout_seconds": settings.experiment_timeout_seconds,
        },
    }


@router.get("/api/research/sessions/{session_id}/reports/{report_id}/export", tags=["reports"])
async def export_research_report(
    session_id: UUID,
    report_id: UUID,
    format: str = Query(default="markdown", pattern="^(markdown|pdf|json|csv|artifacts)$"),
    db: AsyncSession = Depends(get_db),
) -> Response:
    report = (
        await db.execute(
            select(ResearchReport).where(
                ResearchReport.id == report_id,
                ResearchReport.session_id == session_id,
            )
        )
    ).scalar_one_or_none()
    if report is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Report not found.")

    safe_id = str(report_id).split("-")[0]
    if format == "pdf":
        pdf_bytes = ReportGenerator().export_pdf_bytes(report)
        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="research_report_{safe_id}.pdf"'},
        )
    if format == "csv":
        artifacts = (report.structured_spec or {}).get("artifacts", {})
        csv_content = artifacts.get("competitor_analysis.csv")
        if not csv_content:
            import csv, io
            buf = io.StringIO()
            writer = csv.writer(buf)
            writer.writerow(["Platform", "Title", "URL", "Reliability", "Type"])
            for ev in artifacts.get("sources_and_evidence.json", []):
                writer.writerow([ev.get("platform"), ev.get("title"), ev.get("url"), ev.get("reliability"), ev.get("type")])
            csv_content = buf.getvalue()
        return Response(
            content=csv_content,
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="research_data_{safe_id}.csv"'},
        )
    if format == "json":
        import json
        payload = {
            "id": str(report.id),
            "session_id": str(report.session_id),
            "title": report.title,
            "report_type": report.report_type,
            "handoff_ready": report.handoff_ready,
            "created_at": report.created_at.isoformat(),
            "content_markdown": report.content_markdown,
            "structured_spec": report.structured_spec,
        }
        return Response(
            content=json.dumps(payload, indent=2),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="research_report_{safe_id}.json"'},
        )
    if format == "artifacts":
        import json
        return Response(
            content=json.dumps(report.structured_spec.get("artifacts", {}), indent=2),
            media_type="application/json",
            headers={"Content-Disposition": f'attachment; filename="research_artifacts_{safe_id}.json"'},
        )
    return Response(
        content=report.content_markdown,
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="research_report_{safe_id}.md"'},
    )


@router.post("/api/research/sessions/{session_id}/handoffs", status_code=status.HTTP_201_CREATED, tags=["handoffs"])
async def generate_handoffs(
    session_id: UUID,
    payload: HandoffRequest | None = None,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    session = await _get_session_or_404(db, session_id)
    targets = payload.targets if payload else None
    packages = await HandoffGenerator().generate_all(db, session, targets=targets)
    return {
        "session_id": str(session_id),
        "count": len(packages),
        "handoffs": [
            {
                "id": str(p.id),
                "target_agent": p.target_agent,
                "schema_version": p.schema_version,
                "payload": p.payload_json,
            }
            for p in packages
        ],
    }


@router.get("/api/research/sessions/{session_id}/handoffs", tags=["handoffs"])
async def list_handoffs(
    session_id: UUID,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await _get_session_or_404(db, session_id)
    rows = list((await db.execute(select(HandoffPackage).where(HandoffPackage.session_id == session_id))).scalars().all())
    return {
        "session_id": str(session_id),
        "count": len(rows),
        "handoffs": [
            {
                "id": str(p.id),
                "target_agent": p.target_agent,
                "schema_version": p.schema_version,
                "payload": p.payload_json,
                "created_at": p.created_at.isoformat(),
            }
            for p in rows
        ],
    }
