"""Structured JSON logging with OpenTelemetry trace correlation and PII redaction."""

from __future__ import annotations

import json
import logging
import os
import sys
from datetime import UTC, datetime
from typing import Any

from .pii import PiiRedactor, redact_text_local

_RESERVED_RECORD_FIELDS = frozenset(
    {
        "args",
        "asctime",
        "created",
        "exc_info",
        "exc_text",
        "filename",
        "funcName",
        "levelname",
        "levelno",
        "lineno",
        "module",
        "msecs",
        "message",
        "msg",
        "name",
        "pathname",
        "process",
        "processName",
        "relativeCreated",
        "stack_info",
        "taskName",
        "thread",
        "threadName",
    }
)

_SEVERITY_MAP = {
    "DEBUG": "DEBUG",
    "INFO": "INFO",
    "WARNING": "WARNING",
    "ERROR": "ERROR",
    "CRITICAL": "CRITICAL",
}


def _current_trace_fields(project_id: str | None) -> dict[str, str]:
    try:
        from opentelemetry import trace  # type: ignore[import-untyped]
    except ImportError:
        return {}

    span = trace.get_current_span()
    if span is None:
        return {}
    ctx = span.get_span_context()
    if not ctx or not ctx.is_valid:
        return {}

    trace_id = f"{ctx.trace_id:032x}"
    span_id = f"{ctx.span_id:016x}"
    fields = {"trace_id": trace_id, "span_id": span_id}
    if project_id:
        fields["logging.googleapis.com/trace"] = f"projects/{project_id}/traces/{trace_id}"
        fields["logging.googleapis.com/spanId"] = span_id
    return fields


class JsonLogFormatter(logging.Formatter):
    """Formats Python log records as Cloud Logging-compatible, PII-scrubbed JSON."""

    def __init__(
        self,
        *,
        redactor: PiiRedactor | None = None,
        project_id: str | None = None,
    ) -> None:
        super().__init__()
        # Default to fast local regex scrubbing on the logging hot path to avoid
        # recursive RPC calls if Cloud DLP itself logs a warning.
        self._redactor = redactor
        self._project_id = project_id

    def _scrub(self, value: Any) -> Any:
        if self._redactor is not None:
            return self._redactor.redact_object(value)
        if isinstance(value, str):
            return redact_text_local(value)
        if isinstance(value, dict):
            return {str(k): self._scrub(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self._scrub(item) for item in value]
        return value

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "severity": _SEVERITY_MAP.get(record.levelname, "DEFAULT"),
            "logger": record.name,
            "message": self._scrub(record.getMessage()),
        }
        payload.update(_current_trace_fields(self._project_id))

        for key, value in record.__dict__.items():
            if key in _RESERVED_RECORD_FIELDS or key.startswith("_"):
                continue
            payload[key] = self._scrub(value)

        if record.exc_info and record.exc_info[0] is not None:
            payload["exception_type"] = record.exc_info[0].__name__
            payload["exception"] = self._scrub(self.formatException(record.exc_info))

        return json.dumps(payload, default=str, ensure_ascii=True)


def configure_structured_logging(
    *,
    level: str = "INFO",
    project_id: str | None = None,
    redactor: PiiRedactor | None = None,
) -> None:
    """Installs `JsonLogFormatter` on the root logger (idempotent)."""
    root_logger = logging.getLogger()
    resolved_project = project_id or os.getenv("GOOGLE_CLOUD_PROJECT")
    formatter = JsonLogFormatter(redactor=redactor, project_id=resolved_project)

    handler = next(
        (h for h in root_logger.handlers if getattr(h, "_cedar_trail_json", False)),
        None,
    )
    if handler is None:
        root_logger.handlers.clear()
        handler = logging.StreamHandler(sys.stdout)
        handler._cedar_trail_json = True  # type: ignore[attr-defined]
        root_logger.addHandler(handler)

    handler.setFormatter(formatter)
    root_logger.setLevel(getattr(logging, level.upper(), logging.INFO))
