# Architecture Overview (Milestone 1)

## Core Layers

1. **Configuration (`backend/config.py`)**
   - Portable `pydantic-settings` configuration resolved relative to `PROJECT_ROOT`.
   - Explicit database mode: `neon_postgres` when `DATABASE_URL` is configured, or `sqlite_dev` fallback when omitted.

2. **Database & Migrations (`backend/models/`, `backend/database/`, `alembic/`)**
   - Async SQLAlchemy 2.x with 9 core models (`ResearchSession`, `ResearchTask`, `ResearchQuestion`, `ResearchSource`, `ResearchFinding`, `EvidenceRecord`, `ResearchReport`, `AgentExecution`, `BrowserAccessStatus`).
   - Portable `JSONType` (`JSONB` on PostgreSQL, `JSON` on SQLite) and UUID primary keys.

3. **Browser Automation Engine (`backend/browser/manager.py`)**
   - Single isolated Playwright Chromium persistent context under `browser_data/chromium_profile`.
   - Bounded concurrency (`max_concurrent_tabs=3` via `asyncio.Semaphore`), strict timeouts, and DOM/accessibility-first interactions.
   - Explicit CAPTCHA, login-wall, and rate-limit detection (pauses and reports; never bypasses).

4. **Seven Authorised Source Adapters (`backend/sources/`)**
   - `google`, `reddit`, `github`, `youtube`, `linkedin`, `google_scholar`, `kaggle`.
   - Polite per-source rate limiting, unified `SourceSearchResult` / `SourceAccessReport` schemas, and official API extension points (e.g., GitHub REST API).

5. **Sarvam AI & Tool Registry (`backend/ai/`, `backend/tools/`)**
   - Async `SarvamService` with configurable `SARVAM_API_KEY` and `SARVAM_MODEL`, retries, and Pydantic structured output validation.
   - 12 bounded, schema-validated research tools with prompt-injection isolation (`backend/utils/security.py`).
