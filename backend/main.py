"""FastAPI application entrypoint for the Autonomous Research & Intelligence Engine."""

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.agent.manager import get_task_manager
from backend.ai.sarvam import get_sarvam_service
from backend.api import router as api_router
from backend.browser.manager import get_browser_manager
from backend.config import PROJECT_ROOT, get_settings
from backend.database import close_db, init_db
from backend.utils.logging import configure_logging


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize database on startup and clean up tasks, browser & DB resources on shutdown."""
    settings = get_settings()
    configure_logging(settings.log_level)
    await init_db()
    try:
        yield
    finally:
        await get_task_manager().shutdown_all()
        await get_browser_manager().stop()
        await get_sarvam_service().close()
        await close_db()


def create_app() -> FastAPI:
    """Construct and configure the FastAPI application."""
    settings = get_settings()
    app = FastAPI(
        title=settings.app_name,
        version="0.2.0",
        description="Autonomous Deep Research & Intelligence Engine Core API",
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["http://localhost:3000", "http://127.0.0.1:3000", "http://localhost:5173"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(api_router)

    frontend_dir = PROJECT_ROOT / "frontend"
    static_dir = frontend_dir / "static"
    if static_dir.exists():
        app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    @app.get("/", include_in_schema=False)
    async def serve_frontend() -> FileResponse:
        index_path = frontend_dir / "index.html"
        return FileResponse(str(index_path))

    return app


app = create_app()
