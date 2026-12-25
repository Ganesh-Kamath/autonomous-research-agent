"""Optional live integration tests (skipped unless SARVAM_API_KEY & SARVAM_MODEL are configured)."""

import os

import pytest

from backend.ai.sarvam import SarvamService

_LIVE_CONFIGURED = bool(os.getenv("SARVAM_API_KEY") and os.getenv("SARVAM_MODEL"))


@pytest.mark.skipif(not _LIVE_CONFIGURED, reason="Requires configured SARVAM_API_KEY and SARVAM_MODEL")
@pytest.mark.asyncio
async def test_live_sarvam_connectivity() -> None:
    svc = SarvamService()
    resp = await svc.chat([{"role": "user", "content": "Reply with the single word: OK"}], max_tokens=16)
    assert resp.content.strip() != ""
