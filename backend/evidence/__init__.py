"""Evidence capture, hashing, URL normalization, and verification helpers."""

import hashlib
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from backend.models.research import EvidenceRecord
from backend.utils.security import sanitize_untrusted_text

_TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
    "ref",
    "ref_src",
    "si",
    "feature",
}


def normalize_url(url: str) -> str:
    """Normalize URL by stripping fragments, tracking query parameters, and trailing slashes."""
    raw = (url or "").strip()
    if not raw:
        return ""
    parsed = urlparse(raw)
    if not parsed.scheme or not parsed.netloc:
        return raw
    scheme = parsed.scheme.lower()
    netloc = parsed.netloc.lower()
    path = parsed.path.rstrip("/") or "/"
    filtered_qs = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=True)
        if k.lower() not in _TRACKING_PARAMS and not k.lower().startswith("utm_")
    ]
    query = urlencode(sorted(filtered_qs), doseq=True)
    return urlunparse((scheme, netloc, path, "", query, ""))


def extract_root_domain(url: str) -> str:
    """Extract normalized root domain (e.g. 'github.com' from 'https://www.github.com/org/repo')."""
    parsed = urlparse((url or "").strip())
    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    parts = host.split(".")
    if len(parts) >= 2:
        return ".".join(parts[-2:])
    return host or "unknown"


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
        url=normalize_url(url),
        title=title[:512],
        excerpt=cleaned,
        content_hash=compute_content_hash(cleaned),
        trust_level="untrusted_external_data",
        metadata_json=meta,
    )
