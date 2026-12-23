"""FastAPI entrypoint serving the ADK app with persistent storage and Cloud telemetry."""

from __future__ import annotations

import logging
import os
from pathlib import Path

from fastapi import FastAPI
from google.adk.cli.fast_api import get_fast_api_app

from cedar_trail_support.config import Settings, get_settings
from cedar_trail_support.logging_utils import configure_structured_logging
from cedar_trail_support.pii import PiiRedactor
from cedar_trail_support.telemetry import configure_telemetry

logger = logging.getLogger(__name__)


def _session_service_uri(settings: Settings) -> str:
    if settings.session_backend == "vertex" and settings.vertex_agent_engine_id:
        return f"agentengine://{settings.vertex_agent_engine_id}"
    if settings.session_db_url.startswith("sqlite+aiosqlite:///"):
        raw_path = settings.session_db_url.removeprefix("sqlite+aiosqlite:///")
        if raw_path and raw_path != ":memory:":
            Path(raw_path).parent.mkdir(parents=True, exist_ok=True)
    return settings.session_db_url


def _memory_service_uri(settings: Settings) -> str | None:
    if settings.memory_backend == "vertex_memory_bank" and settings.vertex_agent_engine_id:
        return f"agentengine://{settings.vertex_agent_engine_id}"
    return None


def create_server() -> FastAPI:
    """Creates the configured FastAPI application for local or Cloud Run hosting."""
    settings = get_settings()
    settings.resolve_api_key_into_env()
    configure_structured_logging(
        level=settings.log_level,
        project_id=settings.gcp_project,
        redactor=PiiRedactor(mode="local"),
    )
    configure_telemetry(settings)

    serve_web = os.getenv("SERVE_WEB_UI", "false").strip().lower() in {"1", "true", "yes"}
    fastapi_app: FastAPI = get_fast_api_app(
        agents_dir=str(Path(__file__).resolve().parent),
        session_service_uri=_session_service_uri(settings),
        memory_service_uri=_memory_service_uri(settings),
        web=serve_web,
        otel_to_cloud=settings.otel_to_cloud,
    )

    @fastapi_app.get("/healthz", tags=["health"])
    async def healthz() -> dict[str, str]:
        return {"status": "ok", "app": settings.app_name}

    logger.info(
        "Initialized Cedar Trail support FastAPI server.",
        extra={
            "event_type": "server_started",
            "session_backend": settings.session_backend,
            "memory_backend": settings.memory_backend,
            "otel_to_cloud": settings.otel_to_cloud,
            "serve_web": serve_web,
        },
    )
    return fastapi_app


app = create_server()
