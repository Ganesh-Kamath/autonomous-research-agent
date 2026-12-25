# Autonomous Deep Research & Intelligence Engine (Milestone 1)

An autonomous, tool-driven AI research backend built with **FastAPI**, **SQLAlchemy 2.x** (Neon PostgreSQL + explicit SQLite dev fallback), **Playwright Chromium** (isolated persistent profile), **Sarvam AI**, and **7 authorised research source adapters**.

---

## Hardware & Design Constraints

Optimised for Windows 11 laptops (e.g., Intel Core i5-1235U, 16 GB RAM):
- **Zero local LLM inference** (uses Sarvam AI API).
- **Single Chromium process** with **max 3 concurrent tabs**.
- **Bounded timeouts, retries, and automatic tab cleanup**.
- **Prompt-injection isolation** on all extracted web/PDF content.

---

## Project Structure

```text
backend/
  main.py          # FastAPI entrypoint & lifespan
  config.py        # Portable env-based Settings
  api/             # REST endpoints
  agent/           # ResearchPlanner, EvidenceExtractor/Analyzer, AutonomousResearchRunner, TaskManager
  ai/              # Sarvam AI async client & context manager
  browser/         # Playwright Chromium BrowserManager
  experiments/     # SafeExperimentEngine (AST-validated Pandas/NumPy subprocess)
  handoffs/        # Versioned handoffs for Developer, UI/UX, QA, and Data agents
  sources/         # 7 source adapters (Google, Reddit, GitHub, YouTube, LinkedIn, Scholar/arXiv, Kaggle)
  tools/           # ToolRegistry (16 schema-validated, timeout-bounded tools)
  evidence/        # Content hashing & EvidenceRecord helpers
  database/        # Async engine & session management (Neon + SQLite fallback)
  models/          # SQLAlchemy 2.x ORM models (incl. ResearchCheckpoint & HandoffPackage)
  schemas/         # Pydantic API schemas
  reports/         # Adaptive Markdown, PDF (fpdf2) & structured artifact generator
  utils/           # Logging & prompt-injection/secret sanitization
alembic/           # Database migrations
browser_data/      # Isolated Chromium profile & downloads (git-ignored)
frontend/          # Dark-first SPA dashboard (HTML, CSS design system, ES modules)
scripts/           # Portable Windows setup.ps1 and start.ps1
tests/             # Automated pytest suite
docs/              # Architecture documentation
```

---

## Quick Setup on Windows (First or Second Computer)

### 1. Clone from GitHub

```powershell
git clone <YOUR_GITHUB_REPO_URL>
cd Agent
```

### 2. Run Setup Script (or Manual Setup)

```powershell
.\scripts\setup.ps1
```

Or manually:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
playwright install chromium
Copy-Item .env.example .env
.\.venv\Scripts\alembic.exe upgrade head
```

### 3. Configure Environment Variables (`.env`)

Edit `.env` (never commit `.env`):
- **Sarvam AI**: Set `SARVAM_API_KEY` and `SARVAM_MODEL` (no model is hardcoded).
- **Database**: Leave `DATABASE_URL` empty to use the explicit SQLite development fallback (`data/research_dev.db`), or set your Neon PostgreSQL URL (see below).

### 4. Neon PostgreSQL Setup

1. Create a project in [Neon](https://neon.tech).
2. Copy the PostgreSQL connection string into `.env` as `DATABASE_URL`:
   ```env
   DATABASE_URL="postgresql+asyncpg://USER:PASSWORD@ep-xxxx.region.aws.neon.tech/neondb?sslmode=require"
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

The agent **never** uses your everyday Chrome profile and **never** uploads cookies/sessions.

1. Start the backend server.
2. Trigger visible setup mode:
   ```powershell
   Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/browser/setup
   ```
3. Sign in manually to authorised platforms (e.g., LinkedIn, GitHub, Reddit, Kaggle) in the opened Chromium window.
4. Verify session status in headless mode:
   ```powershell
   Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8000/api/browser/check -ContentType "application/json" -Body '{}'
   ```
5. Check persisted status anytime via `GET /api/browser/status`.

---

## Running Automated Tests

```powershell
.\.venv\Scripts\pytest.exe -v
```

---

## Updating from GitHub

```powershell
git pull origin main
.\.venv\Scripts\pip.exe install -r requirements.txt
.\.venv\Scripts\alembic.exe upgrade head
```
