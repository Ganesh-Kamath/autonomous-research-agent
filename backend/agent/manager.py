"""Lightweight asyncio background task manager for autonomous research sessions."""

import asyncio
import logging
from uuid import UUID

from sqlalchemy import select

from backend.agent.loop import AutonomousResearchRunner, get_progress_bus
from backend.database import get_session_factory
from backend.models.research import ResearchSession

logger = logging.getLogger(__name__)


class ResearchTaskManager:
    """Manages non-blocking background asyncio tasks for research sessions."""

    def __init__(self) -> None:
        self._tasks: dict[UUID, asyncio.Task] = {}

    def is_running(self, session_id: UUID) -> bool:
        task = self._tasks.get(session_id)
        return task is not None and not task.done()

    async def start_session(self, session_id: UUID, resume: bool = False) -> str:
        if self.is_running(session_id):
            return "already_running"

        runner = AutonomousResearchRunner()
        task = asyncio.create_task(runner.run_session(session_id, resume=resume))
        self._tasks[session_id] = task
        task.add_done_callback(lambda _: self._tasks.pop(session_id, None))
        return "resumed" if resume else "started"

    async def set_session_status(self, session_id: UUID, new_status: str) -> str:
        factory = get_session_factory()
        async with factory() as db:
            session = (
                await db.execute(select(ResearchSession).where(ResearchSession.id == session_id))
            ).scalar_one_or_none()
            if session is None:
                raise ValueError(f"ResearchSession {session_id} not found.")
            session.status = new_status
            await db.commit()
        get_progress_bus().publish(str(session_id), new_status, {"status": new_status})
        return new_status

    async def shutdown_all(self) -> None:
        for task in list(self._tasks.values()):
            if not task.done():
                task.cancel()
        if self._tasks:
            await asyncio.gather(*self._tasks.values(), return_exceptions=True)
        self._tasks.clear()


_task_manager: ResearchTaskManager | None = None


def get_task_manager() -> ResearchTaskManager:
    global _task_manager
    if _task_manager is None:
        _task_manager = ResearchTaskManager()
    return _task_manager
