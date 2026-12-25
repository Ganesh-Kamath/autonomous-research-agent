"""Evidence capture, hashing, and verification helpers."""

import hashlib
from typing import Any

from backend.models.research import EvidenceRecord
from backend.utils.security import sanitize_untrusted_text


def compute_content_hash(content: str) -> str:
    """Compute SHA-256 digest of extracted content for deduplication."""
    return hashlib.sha256(content.encode("utf-8", errors="ignore")).hexdigest()


def build_evidence_record(
    session_id: Any,
    url: str,
    title: str,
    raw_excerpt: str,
    metadata: dict[str, Any] | None = None,
) -> EvidenceRecord:
    """Construct a sanitized EvidenceRecord ready for persistence."""
    cleaned, warnings = sanitize_untrusted_text(raw_excerpt, max_chars=4000)
    meta = dict(metadata or {})
    if warnings:
        meta["injection_warnings"] = warnings
    return EvidenceRecord(
        session_id=session_id,
        url=url,
        title=title[:512],
        excerpt=cleaned,
        content_hash=compute_content_hash(cleaned),
        trust_level="untrusted_external_data",
        metadata_json=meta,
    )
