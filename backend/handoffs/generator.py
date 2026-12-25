"""Versioned inter-agent handoff package generator for 4 specialised agents."""

from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.research import (
    EvidenceRecord,
    HandoffPackage,
    ResearchFinding,
    ResearchQuestion,
    ResearchSession,
    ResearchTask,
)

HANDOFF_SCHEMA_VERSION = "1.0.0"
TargetAgent = Literal["developer", "ui_ux", "qa", "data"]


class DeveloperHandoffPayload(BaseModel):
    schema_version: str = HANDOFF_SCHEMA_VERSION
    target_agent: Literal["developer"] = "developer"
    session_id: str
    functional_requirements: list[str] = Field(default_factory=list)
    architecture_notes: list[str] = Field(default_factory=list)
    database_schema_hints: list[str] = Field(default_factory=list)
    api_recommendations: list[str] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)
    implementation_tasks: list[dict[str, Any]] = Field(default_factory=list)


class UiUxHandoffPayload(BaseModel):
    schema_version: str = HANDOFF_SCHEMA_VERSION
    target_agent: Literal["ui_ux"] = "ui_ux"
    session_id: str
    user_personas: list[str] = Field(default_factory=list)
    user_pain_points: list[str] = Field(default_factory=list)
    user_journeys: list[str] = Field(default_factory=list)
    competitor_insights: list[str] = Field(default_factory=list)
    ux_recommendations: list[str] = Field(default_factory=list)


class QaHandoffPayload(BaseModel):
    schema_version: str = HANDOFF_SCHEMA_VERSION
    target_agent: Literal["qa"] = "qa"
    session_id: str
    acceptance_criteria: list[str] = Field(default_factory=list)
    edge_cases: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    test_scenarios: list[str] = Field(default_factory=list)
    validation_requirements: list[str] = Field(default_factory=list)


class DataHandoffPayload(BaseModel):
    schema_version: str = HANDOFF_SCHEMA_VERSION
    target_agent: Literal["data"] = "data"
    session_id: str
    dataset_information: list[dict[str, Any]] = Field(default_factory=list)
    relevant_metadata: dict[str, Any] = Field(default_factory=dict)
    data_structures: list[str] = Field(default_factory=list)
    analytical_findings: list[str] = Field(default_factory=list)
    source_references: list[str] = Field(default_factory=list)


class HandoffGenerator:
    """Builds and persists versioned handoff packages for Developer, UI/UX, QA, and Data agents."""

    async def generate_all(
        self,
        db: AsyncSession,
        session: ResearchSession,
        targets: list[TargetAgent] | None = None,
    ) -> list[HandoffPackage]:
        tasks = list(
            (await db.execute(select(ResearchTask).where(ResearchTask.session_id == session.id))).scalars().all()
        )
        questions = list(
            (await db.execute(select(ResearchQuestion).where(ResearchQuestion.session_id == session.id))).scalars().all()
        )
        findings = list(
            (await db.execute(select(ResearchFinding).where(ResearchFinding.session_id == session.id))).scalars().all()
        )
        evidences = list(
            (await db.execute(select(EvidenceRecord).where(EvidenceRecord.session_id == session.id))).scalars().all()
        )

        selected = targets or ["developer", "ui_ux", "qa", "data"]
        packages: list[HandoffPackage] = []
        for agent in selected:
            payload = self._build_payload(agent, session, tasks, questions, findings, evidences)
            pkg = HandoffPackage(
                session_id=session.id,
                target_agent=agent,
                schema_version=HANDOFF_SCHEMA_VERSION,
                payload_json=payload,
            )
            db.add(pkg)
            packages.append(pkg)

        await db.commit()
        for pkg in packages:
            await db.refresh(pkg)
        return packages

    def _build_payload(
        self,
        agent: TargetAgent,
        session: ResearchSession,
        tasks: list[ResearchTask],
        questions: list[ResearchQuestion],
        findings: list[ResearchFinding],
        evidences: list[EvidenceRecord],
    ) -> dict[str, Any]:
        sid = str(session.id)
        finding_summaries = [f"{f.title}: {f.summary}" for f in findings]
        pain_points = [f.summary for f in findings if f.finding_type in ("pain_point", "insight")]
        competitor_notes = [f.summary for f in findings if f.finding_type == "competitor"]
        risks = []
        for f in findings:
            risks.extend((f.structured_data or {}).get("gaps", []))

        if agent == "developer":
            return DeveloperHandoffPayload(
                session_id=sid,
                functional_requirements=[q.question_text for q in questions],
                architecture_notes=finding_summaries[:8],
                database_schema_hints=["Preserve source attribution and session UUID links."],
                api_recommendations=["Expose async status & paginated evidence endpoints."],
                dependencies=["fastapi", "sqlalchemy", "playwright", "sarvamai"],
                implementation_tasks=[
                    {"title": t.title, "type": t.task_type, "priority": t.priority} for t in tasks
                ],
            ).model_dump()

        if agent == "ui_ux":
            return UiUxHandoffPayload(
                session_id=sid,
                user_personas=["Technical Researcher / Product Builder"],
                user_pain_points=pain_points[:10],
                user_journeys=[f"Investigate: {session.title}"],
                competitor_insights=competitor_notes[:8],
                ux_recommendations=["Show transparent confidence scores and direct source citations."],
            ).model_dump()

        if agent == "qa":
            return QaHandoffPayload(
                session_id=sid,
                acceptance_criteria=[
                    "All claims cite persisted EvidenceRecord URLs.",
                    "Insufficient evidence is explicitly reported.",
                ],
                edge_cases=["CAPTCHA or login wall encountered", "Duplicate source URLs"],
                risks=list(dict.fromkeys(risks))[:10],
                test_scenarios=[f"Verify question: {q.question_text}" for q in questions[:6]],
                validation_requirements=["Schema-validate all tool inputs and handoff payloads."],
            ).model_dump()

        datasets = [
            {"title": e.title, "url": e.url, "metadata": e.metadata_json}
            for e in evidences
            if e.source_platform == "kaggle" or e.evidence_type == "dataset"
        ]
        return DataHandoffPayload(
            session_id=sid,
            dataset_information=datasets,
            relevant_metadata={"total_evidence": len(evidences), "platforms": sorted({e.source_platform for e in evidences})},
            data_structures=["EvidenceRecord", "ResearchFinding", "ResearchCheckpoint"],
            analytical_findings=finding_summaries[:10],
            source_references=[e.url for e in evidences[:25]],
        ).model_dump()
