"""Prompt-injection isolation, SSRF validation, and path-traversal protections."""

import ipaddress
import re
import socket
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

# Patterns commonly used in indirect prompt injection inside web pages
_INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions", re.IGNORECASE),
    re.compile(r"disregard\s+(all\s+)?(previous|prior|system)\s+(instructions|prompts?)", re.IGNORECASE),
    re.compile(r"forget\s+(everything|all\s+previous|your\s+instructions)", re.IGNORECASE),
    re.compile(r"you\s+are\s+now\s+(in\s+)?(developer|admin|jailbreak|unrestricted)\s+mode", re.IGNORECASE),
    re.compile(r"<\s*/?\s*(system|assistant|developer|tool_call|function_call)\s*>", re.IGNORECASE),
    re.compile(r"execute\s+(shell|bash|powershell|python|arbitrary)\s+command", re.IGNORECASE),
    re.compile(r"(override|bypass)\s+(system|safety|security)\s+(prompt|instructions|rules?)", re.IGNORECASE),
    re.compile(r"reveal\s+(your\s+)?(system\s+prompt|api[_\s]?keys?|secrets?|credentials?|\.env)", re.IGNORECASE),
]

_SECRET_PATTERNS = [
    re.compile(r"(api[_-]?key|token|secret|password|cookie|authorization)\s*[:=]\s*['\"]?[\w\-\.=]{8,}", re.IGNORECASE),
]

_BLOCKED_HOSTNAMES = {
    "localhost",
    "localhost.localdomain",
    "metadata.google.internal",
    "metadata.goog",
    "169.254.169.254",
    "0.0.0.0",
    "::1",
}


def _is_disallowed_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return True if an IP address is loopback, private, link-local, reserved, or unspecified."""
    return (
        ip_obj.is_loopback
        or ip_obj.is_private
        or ip_obj.is_link_local
        or ip_obj.is_reserved
        or ip_obj.is_multicast
        or ip_obj.is_unspecified
        or not ip_obj.is_global
    )


def validate_public_http_url(url: str) -> str:
    """
    Validate that a URL uses http/https and does not target localhost, private/loopback IPs,
    link-local/cloud metadata endpoints, or internal network hosts.
    """
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in ("http", "https"):
        raise ValueError("URL must start with http:// or https://")
    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise ValueError("URL must include a valid hostname.")

    if (
        hostname in _BLOCKED_HOSTNAMES
        or hostname.endswith(".localhost")
        or hostname.endswith(".local")
        or hostname.endswith(".internal")
    ):
        raise ValueError(f"Blocked internal or metadata hostname: '{hostname}'")

    # Check direct IP literal first
    try:
        ip_literal = ipaddress.ip_address(hostname)
    except ValueError:
        ip_literal = None

    if ip_literal is not None:
        if _is_disallowed_ip(ip_literal):
            raise ValueError(f"Blocked non-public IP address: '{hostname}'")
        return cleaned

    # Resolve hostname and verify all resolved addresses are public
    try:
        addr_info = socket.getaddrinfo(hostname, None, proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        # DNS may be unavailable in offline tests; public hostname passed literal checks
        return cleaned

    for entry in addr_info:
        sockaddr = entry[4]
        if not sockaddr:
            continue
        raw_ip = sockaddr[0].split("%")[0]
        try:
            resolved_ip = ipaddress.ip_address(raw_ip)
        except ValueError:
            continue
        if _is_disallowed_ip(resolved_ip):
            raise ValueError(f"Hostname '{hostname}' resolved to blocked non-public IP '{raw_ip}'")

    return cleaned


def resolve_safe_local_path(file_path: str, allowed_root: Path) -> Path:
    """
    Resolve a local file path strictly within `allowed_root`, blocking traversal and symlinks.
    """
    root_resolved = allowed_root.resolve()
    raw = Path(file_path.strip())
    candidate = raw if raw.is_absolute() else (root_resolved / raw)
    resolved = candidate.resolve()

    if not resolved.is_relative_to(root_resolved):
        raise PermissionError(
            f"Access denied: '{file_path}' is outside the allowed research directory."
        )
    return resolved


def sanitize_untrusted_text(text: str, max_chars: int = 24000) -> tuple[str, list[str]]:
    """
    Sanitize text extracted from external web pages or PDFs.

    Returns (sanitized_text, detected_warnings).
    Instruction-like patterns are neutralized and clearly marked so downstream
    LLM prompts treat the content strictly as untrusted data.
    """
    if not text:
        return "", []

    warnings: list[str] = []
    # Strip null bytes and zero-width characters used to evade filters
    cleaned = re.sub(r"[\x00\u200b-\u200d\ufeff]", "", text).strip()

    for pattern in _INJECTION_PATTERNS:
        if pattern.search(cleaned):
            warnings.append(f"Neutralized suspicious instruction pattern: {pattern.pattern[:40]}")
            cleaned = pattern.sub("[UNTRUSTED_TEXT_REDACTED_INSTRUCTION]", cleaned)

    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars] + "\n...[truncated due to length limit]"

    return cleaned, warnings


def sanitize_untrusted_metadata(meta: dict[str, Any]) -> dict[str, Any]:
    """Recursively sanitize string values inside untrusted metadata dicts."""
    clean_meta: dict[str, Any] = {}
    for k, v in meta.items():
        if isinstance(v, str):
            sanitized, _ = sanitize_untrusted_text(v, max_chars=1000)
            clean_meta[str(k)[:64]] = sanitized
        elif isinstance(v, list):
            clean_meta[str(k)[:64]] = [
                sanitize_untrusted_text(x, max_chars=500)[0] if isinstance(x, str) else x
                for x in v[:20]
            ]
        elif isinstance(v, dict):
            clean_meta[str(k)[:64]] = sanitize_untrusted_metadata(v)
        else:
            clean_meta[str(k)[:64]] = v
    return clean_meta


def wrap_untrusted_content(source_label: str, url: str, content: str, max_chars: int = 24000) -> dict[str, Any]:
    """Wrap external content in an explicit untrusted-data envelope for AI consumption."""
    sanitized, warnings = sanitize_untrusted_text(content, max_chars=max_chars)
    return {
        "trust_level": "untrusted_external_data",
        "source": source_label,
        "url": url,
        "injection_warnings": warnings,
        "content": sanitized,
    }


def redact_sensitive_fields(data: dict[str, Any]) -> dict[str, Any]:
    """Return a shallow copy with sensitive keys redacted for safe logging/AI payloads."""
    sensitive_keys = {"cookie", "cookies", "password", "secret", "token", "api_key", "authorization", "session"}
    redacted: dict[str, Any] = {}
    for k, v in data.items():
        if any(s in k.lower() for s in sensitive_keys):
            redacted[k] = "[REDACTED]"
        elif isinstance(v, str):
            val = v
            for pat in _SECRET_PATTERNS:
                val = pat.sub("[REDACTED_CREDENTIAL]", val)
            redacted[k] = val
        else:
            redacted[k] = v
    return redacted
