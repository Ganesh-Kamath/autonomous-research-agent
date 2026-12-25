# Autonomous Deep Research & Intelligence Engine

An autonomous, tool-driven AI research agent built with **FastAPI**, **SQLAlchemy 2.x** (Neon PostgreSQL + explicit SQLite dev fallback), **Playwright Chromium** (isolated persistent profile), **Sarvam AI V2**, and **7 authorised research source adapters**.

---

## Hardware & Design Constraints

Optimised for Windows 11 laptops (Intel Core i5-1235U, 16 GB RAM, Intel Iris Xe):
- **Zero local LLM inference** (uses Sarvam AI V2 API).
- **Single Chromium process** with **max 3 concurrent tabs**, resource blocking in headless mode, and 5-minute idle shutdown.
- **Bounded timeouts, retries, and automatic tab/session recovery**.
- **Prompt-injection isolation, SSRF protection, and download-directory path containment**.

---

## Project Structure

```text
backend/
  main.py          # FastAPI entrypoint, crash recovery, idle browser reaper & lifespan
  config.py        # Portable env-based Settings
  api/             # REST endpoints & SSE progress stream
  agent/           # ResearchPlanner, EvidenceExtractor/Analyzer, AutonomousResearchRunner, TaskManager
  ai/              # Sarvam AI V2 async client (connection pooling, structured JSON, Retry-After)
  browser/         # Playwright Chromium BrowserManager (isolated profile, resource blocking)
  experiments/     # SafeExperimentEngine (AST-validated Pandas/NumPy isolated subprocess)
  handoffs/        # Grounded versioned handoffs for Developer, UI/UX, QA, and Data agents
  sources/         # 7 source adapters (Google, Reddit, GitHub, YouTube, LinkedIn, Scholar/arXiv, Kaggle)
  tools/           # ToolRegistry (16 schema-validated, timeout-bounded tools)
  evidence/        # URL normalization, content hashing & EvidenceRecord helpers
  database/        # Async engine & session management (Neon + SQLite fallback)
  models/          # SQLAlchemy 2.x ORM models (incl. ResearchCheckpoint & HandoffPackage)
  schemas/         # Pydantic API schemas
  reports/         # Adaptive Markdown, PDF (fpdf2), JSON, CSV & structured artifact generator
  utils/           # Logging, SSRF/path-traversal guards, & prompt-injection/secret sanitization
alembic/           # Database migrations
browser_data/      # Isolated Chromium profile & downloads (git-ignored)
frontend/          # Dark-first SPA dashboard (HTML, CSS design system, vanilla ES modules)
scripts/           # Portable Windows setup.ps1 and start.ps1
tests/             # Automated pytest suite
docs/              # Architecture documentation
```

---

## Quick Setup on Windows 11 (First or Second Computer)

### 1. Clone from GitHub

```powershell
git clone https://github.com/Ganesh-Kamath/autonomous-research-agent.git
cd autonomous-research-agent
```

### 2. Run Setup Script

```powershell
.\scripts\setup.ps1
```

*(The script uses `uv venv --seed` / `uv pip` when `uv` is installed, or standard `python -m venv`, installs Playwright Chromium, creates `.env` from `.env.example`, and runs `alembic upgrade head`.)*

### 3. Configure Environment Variables (`.env`)

Edit `.env` (never commit `.env`):
- **Sarvam AI**:
  - `SARVAM_API_KEY`: Your Sarvam AI API key.
  - `SARVAM_MODEL`: Model ID (e.g., `sarvam-105b` or `deepseekv4.1-flash-1017`).
  - `SARVAM_REASONING_EFFORT`: `none` (recommended for structured JSON), `low`, `medium`, `high`, or `max`.
- **Database**:
  - Leave `DATABASE_URL` empty to use the explicit SQLite development fallback (`data/research_dev.db`), or set your Neon PostgreSQL URL (see below).
- **Research Loop & Optional APIs**:
  - `RESEARCH_MAX_ITERATIONS=8`
  - `RESEARCH_MAX_EXECUTION_SECONDS=300`
  - `RESEARCH_PER_SOURCE_LIMIT=4`
  - `GITHUB_TOKEN=""` (optional personal access token to raise GitHub REST API rate limits)

### 4. Neon PostgreSQL Setup

1. Create a project in [Neon](https://neon.tech).
2. Copy the PostgreSQL connection string into `.env` as `DATABASE_URL` (standard `postgresql://...` URLs with `sslmode=require&channel_binding=require` are automatically normalized for `asyncpg`):
   ```env
   DATABASE_URL="postgresql://USER:PASSWORD@ep-xxxx.region.aws.neon.tech/neondb?sslmode=require"
   ```
3. Run Alembic migrations:
   ```powershell
   .\.venv\Scripts\alembic.exe upgrade head
   ```

*(If `DATABASE_URL` is left empty, the backend starts in `sqlite_dev` mode and reports this explicitly in `/health`, `/api/status`, and the Settings UI.)*

### 5. Launch the Application (Backend + Web Dashboard)

```powershell
.\scripts\start.ps1
```

Then open in your browser:
- **Research Dashboard UI**: `http://127.0.0.1:8000/`
- **Interactive API Docs**: `http://127.0.0.1:8000/docs`
- **Health Check**: `http://127.0.0.1:8000/health`

### 6. Browser Authentication Setup (Isolated Profile)

The agent **never** uses your everyday Chrome profile and **never** uploads cookies/sessions to GitHub, Neon, or Sarvam.

1. Start the backend server and open **Browser Access** in the UI.
2. Click **Open Login** next to any individual source (Google, YouTube, Reddit, GitHub, LinkedIn, Google Scholar, Kaggle) or **Launch Auth Setup**.
3. Sign in manually in the opened Chromium window, then close it or click **Check All Sessions**.

---

## Running Automated Tests

```powershell
.\.venv\Scripts\pytest.exe -v
```

*(Live Sarvam integration tests in `tests/test_integration_live.py` skip cleanly when `SARVAM_API_KEY` / `SARVAM_MODEL` are not configured.)*

---

## Known Limitations

- Platforms with strict anti-bot walls (LinkedIn checkpoints, Google Scholar CAPTCHAs) are never bypassed; the agent stops and falls back to open-access sources (e.g., arXiv API, DuckDuckGo HTML) where permitted.
- Live end-to-end Sarvam and Neon persistence require valid credentials in `.env`.

---

## Updating from GitHub

```powershell
git pull origin main
.\.venv\Scripts\pip.exe install -r requirements.txt
.\.venv\Scripts\alembic.exe upgrade head
```
