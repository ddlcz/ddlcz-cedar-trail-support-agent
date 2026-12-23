"""Persistent session/memory factories, PII-redacting memory wrapper, and async consolidation."""

from __future__ import annotations

import asyncio
import copy
import logging
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from google.adk.memory import BaseMemoryService, InMemoryMemoryService
from google.adk.plugins import BasePlugin

from .config import Settings
from .pii import PiiRedactor, get_pii_redactor

if TYPE_CHECKING:
    from google.adk.agents.invocation_context import InvocationContext
    from google.adk.events import Event
    from google.adk.memory.base_memory_service import SearchMemoryResponse
    from google.adk.sessions import BaseSessionService, Session

logger = logging.getLogger(__name__)


def sanitize_session_for_memory(session: Any, redactor: PiiRedactor) -> Any:
    """Returns a deep copy of `session` with PII scrubbed from state and event text."""
    cloned = copy.deepcopy(session)
    if getattr(cloned, "state", None):
        cloned.state = redactor.redact_object(dict(cloned.state))

    for event in getattr(cloned, "events", ()) or ():
        sanitize_event_inplace(event, redactor)
    return cloned


def sanitize_event_inplace(event: Any, redactor: PiiRedactor) -> Any:
    """Scrubs PII from text, function_call args, and function_response payloads on `event`."""
    content = getattr(event, "content", None)
    for part in getattr(content, "parts", ()) or ():
        text = getattr(part, "text", None)
        if isinstance(text, str) and text:
            part.text = redactor.redact_text(text)
        func_call = getattr(part, "function_call", None)
        if func_call is not None and isinstance(getattr(func_call, "args", None), Mapping):
            func_call.args = redactor.redact_object(dict(func_call.args))
        func_resp = getattr(part, "function_response", None)
        if func_resp is not None and isinstance(getattr(func_resp, "response", None), Mapping):
            func_resp.response = redactor.redact_object(dict(func_resp.response))
    return event


class RedactingMemoryService(BaseMemoryService):
    """Wraps any ADK `BaseMemoryService` to scrub PII before long-term persistence."""

    def __init__(
        self,
        delegate: BaseMemoryService,
        *,
        redactor: PiiRedactor | None = None,
    ) -> None:
        self._delegate = delegate
        self._redactor = redactor or get_pii_redactor()

    async def add_session_to_memory(self, session: Session) -> None:
        sanitized = sanitize_session_for_memory(session, self._redactor)
        await self._delegate.add_session_to_memory(sanitized)

    async def add_events_to_memory(
        self,
        *,
        app_name: str,
        user_id: str,
        events: Sequence[Event],
        session_id: str | None = None,
        custom_metadata: Mapping[str, object] | None = None,
    ) -> None:
        sanitized_events = [
            sanitize_event_inplace(copy.deepcopy(event), self._redactor) for event in events
        ]
        sanitized_meta = (
            self._redactor.redact_object(dict(custom_metadata)) if custom_metadata else None
        )
        await self._delegate.add_events_to_memory(
            app_name=app_name,
            user_id=user_id,
            events=sanitized_events,
            session_id=session_id,
            custom_metadata=sanitized_meta,
        )

    async def search_memory(
        self,
        *,
        app_name: str,
        user_id: str,
        query: str,
    ) -> SearchMemoryResponse:
        scrubbed_query = self._redactor.redact_text(query)
        return await self._delegate.search_memory(
            app_name=app_name,
            user_id=user_id,
            query=scrubbed_query,
        )


class AsyncMemoryConsolidationPlugin(BasePlugin):
    """Persists sanitized session history to memory asynchronously after each run.

    Runs in a tracked background `asyncio.Task` so expensive memory extraction
    and consolidation never block the user-facing response.
    """

    def __init__(
        self,
        *,
        name: str = "async_memory_consolidation",
        redactor: PiiRedactor | None = None,
    ) -> None:
        super().__init__(name=name)
        self._redactor = redactor or get_pii_redactor()
        self._pending_tasks: set[asyncio.Task[None]] = set()

    @property
    def pending_count(self) -> int:
        """Returns the number of in-flight background memory consolidation tasks."""
        return len(self._pending_tasks)

    async def _persist(self, memory_service: Any, sanitized_session: Any) -> None:
        session_id = getattr(sanitized_session, "id", "unknown")
        try:
            await memory_service.add_session_to_memory(sanitized_session)
            logger.info(
                "Completed async memory consolidation for session.",
                extra={"event_type": "memory_consolidated", "session_id": session_id},
            )
        except Exception:
            logger.exception(
                "Async memory consolidation failed.",
                extra={"event_type": "memory_consolidation_error", "session_id": session_id},
            )

    def _on_task_done(self, task: asyncio.Task[None]) -> None:
        self._pending_tasks.discard(task)
        if not task.cancelled():
            exc = task.exception()
            if exc is not None:
                logger.error(
                    "Unhandled exception in background memory task.",
                    extra={"event_type": "memory_task_exception", "error": str(exc)},
                )

    async def after_run_callback(self, *, invocation_context: InvocationContext) -> None:
        memory_service = getattr(invocation_context, "memory_service", None)
        session = getattr(invocation_context, "session", None)
        if memory_service is None or session is None:
            return
        if not getattr(session, "events", None):
            return

        # Snapshot and redact eagerly on the turn boundary so subsequent turns
        # cannot mutate the session while the background task is running.
        sanitized_session = (
            copy.deepcopy(session)
            if isinstance(memory_service, RedactingMemoryService)
            else sanitize_session_for_memory(session, self._redactor)
        )
        task = asyncio.create_task(
            self._persist(memory_service, sanitized_session),
            name=f"consolidate-memory-{getattr(session, 'id', 'session')}",
        )
        self._pending_tasks.add(task)
        task.add_done_callback(self._on_task_done)

        logger.info(
            "Scheduled non-blocking background memory consolidation.",
            extra={
                "event_type": "memory_consolidation_scheduled",
                "session_id": getattr(session, "id", "unknown"),
                "pending_tasks": len(self._pending_tasks),
            },
        )

    async def flush(self) -> None:
        """Awaits all currently scheduled background memory tasks."""
        if not self._pending_tasks:
            return
        await asyncio.gather(*tuple(self._pending_tasks), return_exceptions=True)

    async def close(self) -> None:
        """Drains pending memory tasks gracefully on runner shutdown."""
        await self.flush()


def build_session_service(settings: Settings) -> BaseSessionService:
    """Constructs the configured persistent ADK `SessionService`."""
    if settings.session_backend == "vertex":
        from google.adk.sessions import VertexAiSessionService

        return VertexAiSessionService(
            project=settings.gcp_project,
            location=settings.gcp_location,
            agent_engine_id=settings.vertex_agent_engine_id,
        )

    from google.adk.sessions import DatabaseSessionService

    if settings.session_db_url.startswith("sqlite+aiosqlite:///"):
        raw_path = settings.session_db_url.removeprefix("sqlite+aiosqlite:///")
        if raw_path and raw_path != ":memory:":
            Path(raw_path).parent.mkdir(parents=True, exist_ok=True)
    return DatabaseSessionService(db_url=settings.session_db_url)


def build_memory_service(settings: Settings) -> BaseMemoryService:
    """Constructs the configured `MemoryService` wrapped with active PII redaction."""
    delegate: BaseMemoryService
    if settings.memory_backend == "vertex_memory_bank":
        if not settings.vertex_agent_engine_id:
            raise ValueError(
                "VERTEX_AGENT_ENGINE_ID is required when MEMORY_BACKEND=vertex_memory_bank."
            )
        from google.adk.memory import VertexAiMemoryBankService

        delegate = VertexAiMemoryBankService(
            project=settings.gcp_project,
            location=settings.gcp_location,
            agent_engine_id=settings.vertex_agent_engine_id,
        )
    else:
        delegate = InMemoryMemoryService()

    return RedactingMemoryService(delegate, redactor=get_pii_redactor())
