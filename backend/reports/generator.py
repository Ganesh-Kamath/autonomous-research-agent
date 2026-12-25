"""Comprehensive adaptive Markdown/PDF report & structured artifact generator."""

import csv
import io
import json
from typing import Any
from uuid import UUID

from fpdf import FPDF
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from backend.models.research import (
    EvidenceRecord,
    ResearchFinding,
    ResearchQuestion,
    ResearchReport,
    ResearchSession,
    ResearchTask,
)


def _safe_pdf_text(text: str) -> str:
    """Normalize text for built-in PDF Helvetica font."""
    return text.encode("latin-1", errors="replace").decode("latin-1")


class ReportGenerator:
    """Generates adaptive research reports, PDF exports, and structured artifacts."""

    async def generate_report(
        self,
        db: AsyncSession,
        session: ResearchSession,
        include_artifacts: bool = True,
    ) -> ResearchReport:
        """Build and persist an adaptive Markdown report + optional structured artifacts."""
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

        md = self._render_markdown(session, tasks, questions, findings, evidences)
        artifacts = (
            self._build_artifacts(session, tasks, questions, findings, evidences)
            if include_artifacts
            else {}
        )

        report = ResearchReport(
            session_id=session.id,
            title=f"Research Report: {session.title}"[:255],
            report_type="comprehensive_research_report",
            format="markdown",
            content_markdown=md,
            structured_spec={"artifacts": artifacts, "evidence_count": len(evidences), "finding_count": len(findings)},
            handoff_ready=len(findings) > 0,
        )
        db.add(report)
        await db.commit()
        await db.refresh(report)
        return report

    def _render_markdown(
        self,
        session: ResearchSession,
        tasks: list[ResearchTask],
        questions: list[ResearchQuestion],
        findings: list[ResearchFinding],
        evidences: list[EvidenceRecord],
    ) -> str:
        plan = (session.config_json or {}).get("research_plan", {})
        understanding = plan.get("understanding", {})
        verified = [f for f in findings if f.is_verified]
        gaps: list[str] = []
        for f in findings:
            gaps.extend((f.structured_data or {}).get("gaps", []))

        lines: list[str] = [
            f"# {session.title}",
            "",
            "## 1. Executive Summary",
            f"- **Session Status:** {session.status}",
            f"- **Evidence Collected:** {len(evidences)} record(s)",
            f"- **Synthesized Findings:** {len(findings)} ({len(verified)} multi-source verified)",
            "",
            "## 2. Problem Understanding",
            session.problem_statement,
        ]
        if understanding:
            lines.append(f"- **Domain:** {understanding.get('domain', 'N/A')}")
            if understanding.get("objectives"):
                lines.append("- **Objectives:** " + "; ".join(understanding["objectives"]))

        lines.extend(
            [
                "",
                "## 3. Research Methodology",
                f"Executed {len(tasks)} research track(s) using bounded browser & API tool calls with source attribution and deduplication.",
                "",
                "## 4. Research Questions",
            ]
        )
        if questions:
            for idx, q in enumerate(questions, 1):
                lines.append(f"{idx}. {q.question_text} *(status: {q.status})*")
        else:
            lines.append("*No decomposed questions recorded.*")

        lines.extend(["", "## 5. Key Findings"])
        contradictions_list: list[str] = []
        if findings:
            for f in findings:
                sdata = f.structured_data or {}
                classification = sdata.get("classification")
                if classification == "conflicting_evidence":
                    badge = "CONFLICTING EVIDENCE"
                elif classification == "community_opinion":
                    badge = "COMMUNITY OPINION"
                elif f.is_verified:
                    badge = "VERIFIED FACT"
                else:
                    badge = "UNVERIFIED CLAIM"
                lines.append(f"### {f.title} [{badge} | confidence={f.confidence_score:.2f}]")
                lines.append(f.summary)
                urls = sdata.get("supporting_urls", [])
                if urls:
                    lines.append("- **Sources:** " + ", ".join(urls))
                for c in sdata.get("contradictions", []):
                    contradictions_list.append(f"**{f.title}**: {c}")
                lines.append("")
        else:
            lines.append("*Insufficient evidence collected to produce verified findings.*")

        # Adaptive sections: only include specialized sections when relevant evidence/findings exist
        by_type = {t: [f for f in findings if f.finding_type == t] for t in {f.finding_type for f in findings}}
        adaptive_map = [
            ("pain_point", "6. User Pain Points"),
            ("competitor", "7. Competitor Analysis"),
            ("existing_solution", "8. Existing Solutions"),
            ("technical", "9. Technical Feasibility & Architecture"),
            ("technology_comparison", "10. Technology Comparison"),
            ("academic", "11. Academic Evidence"),
            ("dataset", "12. Dataset Opportunities"),
        ]
        for ftype, heading in adaptive_map:
            items = by_type.get(ftype)
            if items:
                lines.extend(["", f"## {heading}"])
                for item in items:
                    lines.append(f"- **{item.title}**: {item.summary}")

        lines.extend(["", "## 13. Contradictions & Conflicting Evidence"])
        if contradictions_list:
            for c in dict.fromkeys(contradictions_list):
                lines.append(f"- {c}")
        else:
            lines.append("- No direct contradictions detected across collected sources.")

        avg_conf = (sum(f.confidence_score for f in findings) / len(findings)) if findings else 0.0
        platforms = sorted({e.source_platform for e in evidences})
        lines.extend(
            [
                "",
                "## 14. Confidence & Reliability",
                f"- **Average Finding Confidence:** {avg_conf:.2f}",
                f"- **Verified Multi-Source Findings:** {len(verified)} / {len(findings)}",
                f"- **Source Diversity:** {len(platforms)} platform(s) ({', '.join(platforms) if platforms else 'none'})",
            ]
        )

        lines.extend(["", "## 15. Research Gaps"])
        if gaps:
            for g in dict.fromkeys(gaps):
                lines.append(f"- {g}")
        else:
            lines.append("- Explicit evidence gaps were not flagged or evidence is still preliminary.")

        lines.extend(["", "## 16. Recommendations"])
        if verified:
            for v in verified[:5]:
                lines.append(f"- **{v.title}:** {v.summary}")
        else:
            lines.append("- Collect additional multi-source evidence before acting on preliminary claims.")

        lines.extend(["", "## 17. Risks & Limitations"])
        lines.append(
            f"- Session completed with status `{session.status}`; external sources are subject to rate limits and access controls."
        )
        if gaps:
            lines.append(f"- Unresolved gaps ({len(dict.fromkeys(gaps))}) may limit completeness.")

        lines.extend(["", "## 18. Source Bibliography"])
        if evidences:
            for idx, ev in enumerate(evidences, 1):
                lines.append(f"{idx}. [{ev.title or ev.url}]({ev.url}) — `{ev.source_platform}` ({ev.evidence_type})")
        else:
            lines.append("*No external sources recorded.*")

        return "\n".join(lines)

    def _build_artifacts(
        self,
        session: ResearchSession,
        tasks: list[ResearchTask],
        questions: list[ResearchQuestion],
        findings: list[ResearchFinding],
        evidences: list[EvidenceRecord],
    ) -> dict[str, Any]:
        """Build relevant structured artifacts without forcing irrelevant ones."""
        artifacts: dict[str, Any] = {}
        artifacts["sources_and_evidence.json"] = [
            {
                "url": e.url,
                "title": e.title,
                "platform": e.source_platform,
                "type": e.evidence_type,
                "reliability": e.reliability_score,
                "excerpt": e.excerpt[:500],
            }
            for e in evidences
        ]
        artifacts["development_tasks.json"] = [
            {
                "title": t.title,
                "task_type": t.task_type,
                "priority": t.priority,
                "status": t.status,
                "description": t.description,
            }
            for t in tasks
        ]

        # Competitor CSV only if competitor findings exist
        comp_findings = [f for f in findings if f.finding_type == "competitor"]
        if comp_findings:
            buf = io.StringIO()
            writer = csv.writer(buf)
            writer.writerow(["Title", "Summary", "Confidence", "Verified"])
            for cf in comp_findings:
                writer.writerow([cf.title, cf.summary, cf.confidence_score, cf.is_verified])
            artifacts["competitor_analysis.csv"] = buf.getvalue()

        # Datasets JSON only if kaggle/dataset evidence exists
        dataset_ev = [e for e in evidences if e.source_platform == "kaggle" or e.evidence_type == "dataset"]
        if dataset_ev:
            artifacts["datasets.json"] = [
                {"title": d.title, "url": d.url, "metadata": d.metadata_json} for d in dataset_ev
            ]

        return artifacts

    def export_pdf_bytes(self, report: ResearchReport) -> bytes:
        """Render a Markdown report to clean PDF bytes using fpdf2."""
        pdf = FPDF()
        pdf.set_auto_page_break(auto=True, margin=15)
        pdf.add_page()
        pdf.set_font("Helvetica", "B", 14)
        pdf.multi_cell(pdf.epw, 8, _safe_pdf_text(report.title), new_x="LMARGIN", new_y="NEXT")
        pdf.ln(4)

        pdf.set_font("Helvetica", "", 10)
        for line in report.content_markdown.splitlines():
            clean = _safe_pdf_text(line.strip())
            if not clean:
                pdf.ln(3)
                continue
            pdf.set_x(pdf.l_margin)
            if clean.startswith("#"):
                pdf.set_font("Helvetica", "B", 12)
                pdf.multi_cell(pdf.epw, 7, clean.lstrip("# ").strip(), new_x="LMARGIN", new_y="NEXT")
                pdf.set_font("Helvetica", "", 10)
            else:
                pdf.multi_cell(pdf.epw, 6, clean, new_x="LMARGIN", new_y="NEXT")
        return bytes(pdf.output())
