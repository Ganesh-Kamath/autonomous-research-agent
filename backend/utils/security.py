"""Prompt-injection isolation and untrusted content sanitization utilities."""

import re
from typing import Any

# Patterns commonly used in indirect prompt injection inside web pages
_INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?(previous|prior|above)\s+instructions", re.IGNORECASE),
    re.compile(r"disregard\s+(all\s+)?(previous|prior|system)\s+(instructions|prompts?)", re.IGNORECASE),
    re.compile(r"you\s+are\s+now\s+(in\s+)?(developer|admin|jailbreak|unrestricted)\s+mode", re.IGNORECASE),
    re.compile(r"<\s*/?\s*(system|assistant|developer|tool_call|function_call)\s*>", re.IGNORECASE),
    re.compile(r"execute\s+(shell|bash|powershell|python|arbitrary)\s+command", re.IGNORECASE),
]

_SECRET_PATTERNS = [
    re.compile(r"(api[_-]?key|token|secret|password|cookie|authorization)\s*[:=]\s*['\"]?[\w\-\.=]{8,}", re.IGNORECASE),
]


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
    cleaned = text.replace("\x00", "").strip()

    for pattern in _INJECTION_PATTERNS:
        if pattern.search(cleaned):
            warnings.append(f"Neutralized suspicious instruction pattern: {pattern.pattern[:40]}")
            cleaned = pattern.sub("[UNTRUSTED_TEXT_REDACTED_INSTRUCTION]", cleaned)

    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars] + "\n...[truncated due to length limit]"

    return cleaned, warnings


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
