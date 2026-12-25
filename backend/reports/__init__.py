"""Research report and inter-agent handoff specification helpers."""

from typing import Any

from backend.models.research import ResearchReport, ResearchSession


def build_handoff_payload(session: ResearchSession, report: ResearchReport | None = None) -> dict[str, Any]:
    """Create a structured handoff package for downstream specialised agents."""
    return {
        "session_id": str(session.id),
        "title": session.title,
        "problem_statement": session.problem_statement,
        "status": session.status,
        "handoff_metadata": session.handoff_metadata,
        "report": (
            {
                "id": str(report.id),
                "title": report.title,
                "report_type": report.report_type,
                "structured_spec": report.structured_spec,
                "handoff_ready": report.handoff_ready,
            }
            if report
            else None
        ),
    }
