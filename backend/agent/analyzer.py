"""Evidence extraction, deduplication, transparent confidence scoring, and synthesis."""

import logging
from datetime import datetime, timezone
from typing import Any
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.ai.sarvam import SarvamService, get_sarvam_service
from backend.evidence import compute_content_hash
from backend.models.research import (
    AgentExecution,
    EvidenceRecord,
    ResearchFinding,
    ResearchQuestion,
    ResearchSession,
    ResearchTask,
)
from backend.utils.security import sanitize_untrusted_text

logger = logging.getLogger(__name__)

_PLATFORM_RELIABILITY = {
    "arxiv": 0.9,
    "google_scholar": 0.85,
    "github": 0.8,
    "kaggle": 0.78,
    "google": 0.65,
    "youtube": 0.55,
    "reddit": 0.5,
    "linkedin": 0.55,
    "web": 0.6,
}


class ConfidenceFactors(BaseModel):
    """Transparent, non-fabricated evidence confidence breakdown."""

    source_quality: float = Field(..., ge=0.0, le=1.0)
    recency: float = Field(..., ge=0.0, le=1.0)
    independence: float = Field(..., ge=0.0, le=1.0)
    directness: float = Field(..., ge=0.0, le=1.0)
    corroboration: float = Field(..., ge=0.0, le=1.0)
    overall_score: float = Field(..., ge=0.0, le=1.0)
    rationale: str


def compute_transparent_confidence(evidences: list[EvidenceRecord]) -> ConfidenceFactors:
    """Compute transparent confidence factors strictly from observed EvidenceRecords."""
    if not evidences:
        return ConfidenceFactors(
            source_quality=0.0,
            recency=0.0,
            independence=0.0,
            directness=0.0,
            corroboration=0.0,
            overall_score=0.0,
            rationale="No supporting evidence records collected.",
        )

    avg_quality = sum(e.reliability_score for e in evidences) / len(evidences)
    platforms = {e.source_platform for e in evidences}
    independence = min(1.0, len(platforms) / 3.0)
    corroboration = min(1.0, len(evidences) / 4.0)
    # Directness is higher when excerpt has substantive content (>120 chars)
    substantive = sum(1 for e in evidences if len(e.excerpt) >= 120)
    directness = substantive / len(evidences)
    # Recency: captured in current session; check if marked stale in metadata
    stale_count = sum(1 for e in evidences if (e.metadata_json or {}).get("stale", False))
    recency = max(0.2, 1.0 - (stale_count / len(evidences)) * 0.6)

    overall = round(
        0.30 * avg_quality
        + 0.20 * independence
        + 0.20 * corroboration
        + 0.15 * directness
        + 0.15 * recency,
        3,
    )
    return ConfidenceFactors(
        source_quality=round(avg_quality, 3),
        recency=round(recency, 3),
        independence=round(independence, 3),
        directness=round(directness, 3),
        corroboration=round(corroboration, 3),
        overall_score=overall,
        rationale=(
            f"Computed from {len(evidences)} evidence record(s) across "
            f"{len(platforms)} independent platform(s)."
        ),
    )


class SynthesizedFindingItem(BaseModel):
    title: str
    summary: str
    finding_type: str = "insight"
    supporting_urls: list[str] = Field(default_factory=list)
    contradictions: list[str] = Field(default_factory=list)
    is_opinion_or_unverified: bool = False


class SynthesisOutput(BaseModel):
    findings: list[SynthesizedFindingItem] = Field(default_factory=list)
    identified_gaps: list[str] = Field(default_factory=list)


class EvidenceExtractor:
    """Extracts and deduplicates EvidenceRecords from tool outputs."""

    async def extract_from_tool_output(
        self,
        db: AsyncSession,
        session_id: UUID,
        tool_name: str,
        tool_data: dict[str, Any],
        question_id: UUID | None = None,
    ) -> list[EvidenceRecord]:
        """Parse structured tool output into deduplicated EvidenceRecord rows."""
        candidates: list[dict[str, Any]] = []

        if tool_name in ("web_search", "search_academic_papers", "search_datasets", "search_arxiv_papers"):
            for item in tool_data.get("items", []):
                candidates.append(
                    {
                        "url": item.get("url", ""),
                        "title": item.get("title", ""),
                        "excerpt": item.get("snippet", "") or item.get("title", ""),
                        "source_platform": item.get("source_key", "web"),
                        "evidence_type": "search_result",
                        "metadata": item.get("metadata", {}),
                    }
                )
        elif tool_name == "extract_page" and tool_data.get("content"):
            candidates.append(
                {
                    "url": tool_data.get("url", ""),
                    "title": (tool_data.get("metadata") or {}).get("title", ""),
                    "excerpt": tool_data.get("content", "")[:2500],
                    "source_platform": "web",
                    "evidence_type": "webpage_excerpt",
                    "metadata": tool_data.get("metadata", {}),
                }
            )
        elif tool_name in ("investigate_github", "investigate_github_deep") and tool_data.get("ok"):
            summary = (
                f"{tool_data.get('full_name')}: {tool_data.get('description') or ''} | "
                f"stars={tool_data.get('stars')}, lang={tool_data.get('language')}, "
                f"license={tool_data.get('license')}. "
                f"README: {(tool_data.get('readme_excerpt') or '')[:1200]}"
            )
            candidates.append(
                {
                    "url": tool_data.get("url", ""),
                    "title": tool_data.get("full_name", "GitHub Repository"),
                    "excerpt": summary,
                    "source_platform": "github",
                    "evidence_type": "technical_repository",
                    "metadata": {
                        "stars": tool_data.get("stars"),
                        "root_files": tool_data.get("root_files", []),
                        "recent_releases": tool_data.get("recent_releases", []),
                    },
                }
            )
        elif tool_name == "read_pdf" and tool_data.get("content"):
            candidates.append(
                {
                    "url": tool_data.get("url_or_path", ""),
                    "title": f"PDF Document ({tool_data.get('pages_read', 0)} pages read)",
                    "excerpt": tool_data.get("content", "")[:2500],
                    "source_platform": "google_scholar",
                    "evidence_type": "document_pdf",
                    "metadata": {"total_pages": tool_data.get("total_pages")},
                }
            )
        elif tool_name == "inspect_video" and tool_data.get("ok"):
            candidates.append(
                {
                    "url": tool_data.get("url", ""),
                    "title": tool_data.get("title", "YouTube Video"),
                    "excerpt": tool_data.get("description", "") or tool_data.get("title", ""),
                    "source_platform": "youtube",
                    "evidence_type": "video_metadata",
                    "metadata": {"observation_scope": tool_data.get("observation_scope", "metadata_only")},
                }
            )

        existing_rows = (
            await db.execute(
                select(EvidenceRecord.url, EvidenceRecord.content_hash).where(
                    EvidenceRecord.session_id == session_id
                )
            )
        ).all()
        seen_urls = {r[0] for r in existing_rows}
        seen_hashes = {r[1] for r in existing_rows if r[1]}

        created: list[EvidenceRecord] = []
        for cand in candidates:
            url = (cand["url"] or "").strip()
            if not url or url in seen_urls:
                continue
            cleaned_excerpt, warnings = sanitize_untrusted_text(cand["excerpt"], max_chars=3000)
            content_hash = compute_content_hash(cleaned_excerpt)
            if content_hash in seen_hashes:
                continue

            platform = cand["source_platform"]
            meta = dict(cand.get("metadata") or {})
            if warnings:
                meta["injection_warnings"] = warnings

            rec = EvidenceRecord(
                session_id=session_id,
                question_id=question_id,
                url=url[:2048],
                title=(cand["title"] or "")[:512],
                source_platform=platform[:64],
                evidence_type=cand["evidence_type"][:64],
                reliability_score=_PLATFORM_RELIABILITY.get(platform, 0.55),
                excerpt=cleaned_excerpt,
                content_hash=content_hash,
                trust_level="untrusted_external_data",
                metadata_json=meta,
            )
            db.add(rec)
            seen_urls.add(url)
            seen_hashes.add(content_hash)
            created.append(rec)

        if created:
            await db.flush()
        return created


class EvidenceAnalyzer:
    """Analyses collected evidence, detects contradictions/gaps, and verifies findings."""

    def __init__(self, sarvam: SarvamService | None = None) -> None:
        self.sarvam = sarvam or get_sarvam_service()

    async def analyze_and_synthesize(
        self,
        db: AsyncSession,
        session: ResearchSession,
    ) -> list[ResearchFinding]:
        """Synthesize verified findings from collected EvidenceRecords."""
        evidences = list(
            (
                await db.execute(
                    select(EvidenceRecord).where(EvidenceRecord.session_id == session.id)
                )
            ).scalars().all()
        )
        questions = list(
            (
                await db.execute(
                    select(ResearchQuestion).where(ResearchQuestion.session_id == session.id)
                )
            ).scalars().all()
        )

        if not evidences:
            finding = ResearchFinding(
                session_id=session.id,
                title="Insufficient Evidence Collected",
                summary="No external evidence records were collected; cannot verify claims.",
                finding_type="gap",
                confidence_score=0.0,
                is_verified=False,
                confidence_factors_json=compute_transparent_confidence([]).model_dump(),
                structured_data={"gaps": ["No sources were successfully retrieved."]},
            )
            db.add(finding)
            await db.commit()
            return [finding]

        compact_evidence = [
            {
                "url": e.url,
                "platform": e.source_platform,
                "type": e.evidence_type,
                "title": e.title[:120],
                "excerpt": e.excerpt[:400],
            }
            for e in evidences[:25]
        ]

        cfg = session.config_json or {}
        focus_areas = [str(f) for f in (cfg.get("focus_areas") or []) if f]
        focus_str = ", ".join(focus_areas) if focus_areas else "general"

        execution = AgentExecution(
            session_id=session.id,
            agent_name="EvidenceAnalyzer",
            step_name="synthesize_and_verify",
            status="started",
            model_used=self.sarvam.model or None,
            input_summary={"evidence_count": len(evidences), "focus_areas": focus_areas},
        )
        db.add(execution)
        await db.flush()

        synthesis = await self.sarvam.chat_structured(
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are an objective research analyst. Synthesize findings strictly from the "
                        "provided evidence records, prioritizing the user's focus areas. Cite ONLY exact URLs "
                        "from the evidence. Separate verified facts from opinions/speculation, note contradictions, "
                        "and explicitly list unresolved gaps."
                    ),
                },
                {
                    "role": "user",
                    "content": (
                        f"Problem: {session.problem_statement}\n"
                        f"Focus Areas: {focus_str}\n"
                        f"Questions: {[q.question_text for q in questions]}\n"
                        f"Evidence: {compact_evidence}"
                    ),
                },
            ],
            response_model=SynthesisOutput,
            max_tokens=2000,
        )

        ev_by_url = {e.url: e for e in evidences}
        created_findings: list[ResearchFinding] = []
        for item in synthesis.findings:
            matched_ev = [ev_by_url[u] for u in item.supporting_urls if u in ev_by_url]
            factors = compute_transparent_confidence(matched_ev)
            is_verified = (
                not item.is_opinion_or_unverified
                and len({e.source_platform for e in matched_ev}) >= 2
                and factors.overall_score >= 0.55
            )
            finding = ResearchFinding(
                session_id=session.id,
                title=item.title[:255],
                summary=item.summary,
                finding_type=item.finding_type[:64],
                confidence_score=factors.overall_score,
                is_verified=is_verified,
                confidence_factors_json=factors.model_dump(),
                structured_data={
                    "supporting_urls": [e.url for e in matched_ev],
                    "contradictions": item.contradictions,
                    "is_opinion_or_unverified": item.is_opinion_or_unverified,
                    "gaps": synthesis.identified_gaps,
                },
            )
            db.add(finding)
            created_findings.append(finding)

        # Update ResearchQuestion lifecycle (status, answer_summary, confidence_score)
        ev_by_question: dict[UUID, list[EvidenceRecord]] = {}
        for ev in evidences:
            if ev.question_id is not None:
                ev_by_question.setdefault(ev.question_id, []).append(ev)

        for q in questions:
            q_evs = ev_by_question.get(q.id, [])
            if q_evs:
                q_factors = compute_transparent_confidence(q_evs)
                q.status = "answered"
                q.confidence_score = q_factors.overall_score
                q.answer_summary = "; ".join(
                    f"{e.title[:80]} ({e.source_platform})" for e in q_evs[:3]
                )
            elif created_findings:
                q.status = "partial"
                q.confidence_score = round(
                    sum(f.confidence_score for f in created_findings) / len(created_findings), 3
                )
                q.answer_summary = created_findings[0].summary[:300]

        # Update ResearchTask lifecycle
        tasks = list(
            (
                await db.execute(
                    select(ResearchTask).where(ResearchTask.session_id == session.id)
                )
            ).scalars().all()
        )
        for task in tasks:
            task_qs = [q for q in questions if q.task_id == task.id]
            if task_qs and all(q.status == "answered" for q in task_qs):
                task.status = "completed"
                task.result_summary = f"Answered {len(task_qs)} research question(s)."
            elif task_qs and any(q.status in ("answered", "partial") for q in task_qs):
                task.status = "partial"
                task.result_summary = "Partially investigated based on available evidence."
            elif created_findings:
                task.status = "completed"
                task.result_summary = f"Synthesized {len(created_findings)} session finding(s)."

        execution.status = "completed"
        raw_usage = getattr(self.sarvam, "last_usage", None)
        execution.token_usage = dict(raw_usage) if isinstance(raw_usage, dict) else {}
        execution.output_summary = {
            "findings_count": len(created_findings),
            "gaps_count": len(synthesis.identified_gaps),
        }
        execution.completed_at = datetime.now(timezone.utc)
        await db.commit()
        return created_findings
