# Architecture Overview

## Core Layers

1. **Configuration (`backend/config.py`)**
   - Portable `pydantic-settings` configuration resolved relative to `PROJECT_ROOT`.
   - Explicit database mode: `neon_postgres` when `DATABASE_URL` is configured (normalizing `sslmode` and stripping `channel_binding` for `asyncpg`), or `sqlite_dev` fallback when omitted.

2. **Database, Migrations & Crash Recovery (`backend/models/`, `backend/database/`, `alembic/`, `backend/main.py`)**
   - Async SQLAlchemy 2.x with 11 ORM models (`ResearchSession`, `ResearchTask`, `ResearchQuestion`, `ResearchSource`, `ResearchFinding`, `EvidenceRecord`, `ResearchReport`, `AgentExecution`, `BrowserAccessStatus`, `ResearchCheckpoint`, `HandoffPackage`).
   - Portable `JSONType` (`JSONB` on PostgreSQL, `JSON` on SQLite) and UUID primary keys.
   - Startup crash recovery marks orphaned `running`/`started` sessions as `interrupted` while preserving checkpoints.

3. **Browser Automation Engine (`backend/browser/manager.py`)**
   - Single isolated Playwright Chromium persistent context under `browser_data/chromium_profile`.
   - Bounded concurrency (`max_concurrent_tabs=3` via `asyncio.Semaphore`), headless media/analytics resource blocking, 5-minute idle shutdown, context close/crash recovery, and setup-window protection.
   - Visible-text/URL/title CAPTCHA, login-wall, and rate-limit detection (never bypasses).

4. **Seven Authorised Source Adapters (`backend/sources/`)**
   - `google` (with DuckDuckGo HTML fallback), `reddit` (public JSON + Old Reddit), `github` (official REST API + `GITHUB_TOKEN` + parallel deep inspection), `youtube` (`ytInitialData` + permitted captions), `linkedin` (opt-in authenticated), `google_scholar` (with arXiv API fallback), `kaggle`.

5. **Sarvam AI V2 & Autonomous Loop (`backend/ai/`, `backend/agent/`, `backend/tools/`)**
   - Persistent `httpx.AsyncClient` pool, `response_format` (`json_schema` / `json_object`), configurable `reasoning_effort`, `Retry-After` handling, and JSON repair.
   - 16 schema-validated, timeout-bounded tools (`backend/tools/`) with SSRF validation and download-directory path containment (`backend/utils/security.py`), plus `SafeExperimentEngine` (`backend/experiments/runner.py`).
   - `AutonomousResearchRunner` provides compact tool schemas, observation digests, `target_sources` & `focus_areas` enforcement, duplicate/failing-source guards, partial synthesis recovery, and task/question lifecycle updates.

6. **Reports & Inter-Agent Handoffs (`backend/reports/`, `backend/handoffs/`)**
   - Adaptive 18-section Markdown reports (including contradictions, confidence breakdown, and bibliography) with PDF, JSON, CSV, and artifact exports.
   - Research-grounded versioned handoffs (`developer`, `ui_ux`, `qa`, `data`) synthesized via Sarvam with deterministic fallbacks.
