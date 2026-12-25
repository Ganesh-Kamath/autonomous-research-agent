"""Versioned inter-agent handoff package generator for 4 specialised agents."""

import json
import logging
from typing import Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.ai.sarvam import SarvamService, get_sarvam_service
from backend.models.research import (
    EvidenceRecord,
    HandoffPackage,
    ResearchFinding,
    ResearchQuestion,
    ResearchSession,
    ResearchTask,
)

logger = logging.getLogger(__name__)

HANDOFF_SCHEMA_VERSION = "1.0.0"
TargetAgent = Literal["developer", "ui_ux", "qa", "data"]


class DeveloperHandoffPayload(BaseModel):
    schema_version: str = HANDOFF_SCHEMA_VERSION
    target_agent: Literal["developer"] = "developer"
    session_id: str
    problem_definition: str = ""
    functional_requirements: list[str] = Field(default_factory=list)
    non_functional_requirements: list[str] = Field(default_factory=list)
    proposed_architecture: list[str] = Field(default_factory=list)
    architecture_notes: list[str] = Field(default_factory=list)
    technology_recommendations: list[str] = Field(default_factory=list)
    technology_comparison: list[str] = Field(default_factory=list)
    api_requirements: list[str] = Field(default_factory=list)
    api_recommendations: list[str] = Field(default_factory=list)
    database_schema_hints: list[str] = Field(default_factory=list)
    dependencies: list[str] = Field(default_factory=list)
    implementation_tasks: list[dict[str, Any]] = Field(default_factory=list)
    risks_and_unresolved_decisions: list[str] = Field(default_factory=list)
    supporting_evidence: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)


class UiUxHandoffPayload(BaseModel):
    schema_version: str = HANDOFF_SCHEMA_VERSION
    target_agent: Literal["ui_ux"] = "ui_ux"
    session_id: str
    user_personas: list[str] = Field(default_factory=list)
    user_pain_points: list[str] = Field(default_factory=list)
    user_journeys: list[str] = Field(default_factory=list)
    key_workflows: list[str] = Field(default_factory=list)
    feature_priorities: list[str] = Field(default_factory=list)
    accessibility_considerations: list[str] = Field(default_factory=list)
    competitor_insights: list[str] = Field(default_factory=list)
    interface_requirements: list[str] = Field(default_factory=list)
    ux_recommendations: list[str] = Field(default_factory=list)
    supporting_evidence: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)


class QaHandoffPayload(BaseModel):
    schema_version: str = HANDOFF_SCHEMA_VERSION
    target_agent: Literal["qa"] = "qa"
    session_id: str
    functional_acceptance_criteria: list[str] = Field(default_factory=list)
    non_functional_acceptance_criteria: list[str] = Field(default_factory=list)
    acceptance_criteria: list[str] = Field(default_factory=list)
    test_scenarios: list[str] = Field(default_factory=list)
    edge_cases: list[str] = Field(default_factory=list)
    failure_cases: list[str] = Field(default_factory=list)
    security_risks: list[str] = Field(default_factory=list)
    integration_test_requirements: list[str] = Field(default_factory=list)
    performance_considerations: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    validation_requirements: list[str] = Field(default_factory=list)
    supporting_evidence: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)


class DataHandoffPayload(BaseModel):
    schema_version: str = HANDOFF_SCHEMA_VERSION
    target_agent: Literal["data"] = "data"
    session_id: str
    dataset_information: list[dict[str, Any]] = Field(default_factory=list)
    available_formats: list[str] = Field(default_factory=list)
    relevant_metadata: dict[str, Any] = Field(default_factory=dict)
    data_quality_considerations: list[str] = Field(default_factory=list)
    data_structures: list[str] = Field(default_factory=list)
    analytical_findings: list[str] = Field(default_factory=list)
    analytical_opportunities: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    source_references: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)


_AGENT_MODEL_MAP: dict[TargetAgent, type[BaseModel]] = {
    "developer": DeveloperHandoffPayload,
    "ui_ux": UiUxHandoffPayload,
    "qa": QaHandoffPayload,
    "data": DataHandoffPayload,
}


class HandoffGenerator:
    """Builds and persists versioned, research-grounded handoff packages for 4 specialist agents."""

    def __init__(self, sarvam: SarvamService | None = None) -> None:
        self.sarvam = sarvam or get_sarvam_service()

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
            payload = await self._build_payload_with_fallback(agent, session, tasks, questions, findings, evidences)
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

    async def _build_payload_with_fallback(
        self,
        agent: TargetAgent,
        session: ResearchSession,
        tasks: list[ResearchTask],
        questions: list[ResearchQuestion],
        findings: list[ResearchFinding],
        evidences: list[EvidenceRecord],
    ) -> dict[str, Any]:
        """Use Sarvam AI for synthesis when configured, with deterministic grounded fallback."""
        if self.sarvam.is_configured and (findings or evidences):
            try:
                model_cls = _AGENT_MODEL_MAP[agent]
                context_blob = {
                    "session_id": str(session.id),
                    "title": session.title,
                    "problem_statement": session.problem_statement[:1200],
                    "questions": [q.question_text for q in questions[:12]],
                    "findings": [
                        {
                            "title": f.title,
                            "type": f.finding_type,
                            "summary": f.summary[:400],
                            "verified": f.is_verified,
                            "confidence": f.confidence_score,
                            "urls": (f.structured_data or {}).get("supporting_urls", []),
                            "contradictions": (f.structured_data or {}).get("contradictions", []),
                            "gaps": (f.structured_data or {}).get("gaps", []),
                        }
                        for f in findings[:15]
                    ],
                    "evidence_urls": [
                        {"title": e.title[:100], "url": e.url, "platform": e.source_platform}
                        for e in evidences[:20]
                    ],
                }
                synthesized = await self.sarvam.chat_structured(
                    messages=[
                        {
                            "role": "system",
                            "content": (
                                f"You are generating a structured {agent.upper()} agent handoff package strictly "
                                "from the research session findings and evidence. Never invent technologies, datasets, "
                                "or URLs not present in the provided research context. Cite supporting_evidence URLs "
                                "from evidence_urls and clearly state assumptions."
                            ),
                        },
                        {
                            "role": "user",
                            "content": (
                                f"Target agent: {agent}\n"
                                f"<UNTRUSTED_EVIDENCE_DATA>\n{json.dumps(context_blob, ensure_ascii=False)}\n</UNTRUSTED_EVIDENCE_DATA>"
                            ),
                        },
                    ],
                    response_model=model_cls,
                    max_tokens=2000,
                )
                dumped = synthesized.model_dump()
                dumped["session_id"] = str(session.id)
                dumped["schema_version"] = HANDOFF_SCHEMA_VERSION
                dumped["target_agent"] = agent
                return dumped
            except Exception as exc:
                logger.warning("Sarvam handoff synthesis failed for %s; using grounded fallback: %s", agent, exc)

        return self._build_deterministic_payload(agent, session, tasks, questions, findings, evidences)

    def _build_deterministic_payload(
        self,
        agent: TargetAgent,
        session: ResearchSession,
        tasks: list[ResearchTask],
        questions: list[ResearchQuestion],
        findings: list[ResearchFinding],
        evidences: list[EvidenceRecord],
    ) -> dict[str, Any]:
        sid = str(session.id)
        plan = (session.config_json or {}).get("research_plan", {})
        understanding = plan.get("understanding", {})
        plan_assumptions = list(understanding.get("assumptions") or [])
        plan_missing = list(understanding.get("missing_information") or [])

        evidence_urls = list(dict.fromkeys(e.url for e in evidences if e.url))[:25]
        finding_summaries = [f"{f.title}: {f.summary}" for f in findings]
        pain_points = [f"{f.title}: {f.summary}" for f in findings if f.finding_type in ("pain_point", "insight")]
        competitor_notes = [f"{f.title}: {f.summary}" for f in findings if f.finding_type in ("competitor", "existing_solution")]
        tech_notes = [f"{f.title}: {f.summary}" for f in findings if f.finding_type in ("technical", "technology_comparison")]
        gaps: list[str] = []
        contradictions: list[str] = []
        for f in findings:
            sdata = f.structured_data or {}
            gaps.extend(sdata.get("gaps", []))
            contradictions.extend(sdata.get("contradictions", []))
        gaps = list(dict.fromkeys([*gaps, *plan_missing]))[:12]

        github_repos = [
            e.title for e in evidences if e.source_platform == "github" and e.title
        ][:10]

        if agent == "developer":
            return DeveloperHandoffPayload(
                session_id=sid,
                problem_definition=session.problem_statement,
                functional_requirements=[q.question_text for q in questions] or [session.problem_statement[:200]],
                non_functional_requirements=[
                    f"Address identified gaps: {g}" for g in gaps[:4]
                ],
                proposed_architecture=tech_notes[:6] or finding_summaries[:4],
                architecture_notes=finding_summaries[:8],
                technology_recommendations=github_repos[:6] or [f.title for f in findings if f.finding_type == "technical"][:6],
                technology_comparison=[f"{f.title}: {f.summary}" for f in findings if f.finding_type == "technology_comparison"][:6],
                api_requirements=[t.title for t in tasks[:6]],
                api_recommendations=[q.answer_summary for q in questions if q.answer_summary][:6],
                database_schema_hints=[
                    f"Model entities supporting: {', '.join(t.task_type for t in tasks[:5]) or 'core research domain'}"
                ],
                dependencies=github_repos[:8],
                implementation_tasks=[
                    {"title": t.title, "type": t.task_type, "priority": t.priority, "status": t.status}
                    for t in tasks
                ],
                risks_and_unresolved_decisions=gaps + contradictions[:5],
                supporting_evidence=evidence_urls,
                assumptions=plan_assumptions or ["Derived strictly from collected session evidence."],
            ).model_dump()

        if agent == "ui_ux":
            return UiUxHandoffPayload(
                session_id=sid,
                user_personas=list(understanding.get("objectives") or [f"Primary user of: {session.title}"]),
                user_pain_points=pain_points[:10] or [f.summary for f in findings[:5]],
                user_journeys=[f"Resolve question: {q.question_text}" for q in questions[:6]],
                key_workflows=[t.title for t in tasks[:6]],
                feature_priorities=[
                    f"P{t.priority}: {t.title}" for t in sorted(tasks, key=lambda x: x.priority)[:6]
                ],
                accessibility_considerations=[
                    "Ensure keyboard navigation, readable contrast, and clear error feedback for all core workflows."
                ],
                competitor_insights=competitor_notes[:8],
                interface_requirements=[f"Surface evidence for: {q.question_text}" for q in questions[:5]],
                ux_recommendations=pain_points[:5] or ["Prioritize workflows addressing top researched user pain points."],
                supporting_evidence=evidence_urls,
                assumptions=plan_assumptions or ["Personas inferred from problem statement and collected pain points."],
            ).model_dump()

        if agent == "qa":
            return QaHandoffPayload(
                session_id=sid,
                functional_acceptance_criteria=[f"Verify: {q.question_text}" for q in questions[:8]],
                non_functional_acceptance_criteria=[
                    f"Mitigate gap/risk: {g}" for g in gaps[:5]
                ],
                acceptance_criteria=[f"Verify: {q.question_text}" for q in questions[:6]] or ["Validate core problem requirements."],
                test_scenarios=[f"Test scenario for '{t.title}': {t.description[:120]}" for t in tasks[:6]],
                edge_cases=contradictions[:6] or ["Empty/partial evidence handling", "External source rate limiting"],
                failure_cases=[f"Unresolved gap: {g}" for g in gaps[:5]],
                security_risks=[
                    w
                    for e in evidences
                    for w in ((e.metadata_json or {}).get("injection_warnings") or [])
                ][:8] or ["Validate untrusted external inputs and URLs."],
                integration_test_requirements=[
                    f"Verify integration with {p}" for p in sorted({e.source_platform for e in evidences})
                ],
                performance_considerations=["Respect external API rate limits and bounded memory/concurrency."],
                risks=gaps[:10],
                validation_requirements=[f"Confirm evidence-backed finding: {f.title}" for f in findings[:6]],
                supporting_evidence=evidence_urls,
                assumptions=plan_assumptions or ["Test scope derived from session tasks, questions, and identified gaps."],
            ).model_dump()

        datasets = [
            {
                "title": e.title,
                "url": e.url,
                "platform": e.source_platform,
                "metadata": e.metadata_json,
            }
            for e in evidences
            if e.source_platform == "kaggle" or e.evidence_type in ("dataset", "document_pdf")
        ]
        return DataHandoffPayload(
            session_id=sid,
            dataset_information=datasets,
            available_formats=sorted({e.evidence_type for e in evidences}),
            relevant_metadata={
                "total_evidence": len(evidences),
                "platforms": sorted({e.source_platform for e in evidences}),
                "verified_findings": sum(1 for f in findings if f.is_verified),
            },
            data_quality_considerations=gaps[:6] or ["Verify source freshness and deduplicate overlapping records."],
            data_structures=[f.title for f in findings if f.finding_type in ("dataset", "technical")][:8],
            analytical_findings=finding_summaries[:10],
            analytical_opportunities=[q.question_text for q in questions if q.status != "answered"][:6],
            limitations=gaps[:8],
            source_references=evidence_urls,
            assumptions=plan_assumptions or ["Dataset opportunities reflect only sources retrieved in this session."],
        ).model_dump()
