"""OpenTelemetry distributed tracing setup for local dev and Google Cloud Trace."""

from __future__ import annotations

import logging
from typing import Any

from .config import Settings

logger = logging.getLogger(__name__)
_configured = False


def configure_telemetry(settings: Settings) -> None:
    """Configures OpenTelemetry tracing via ADK's GCP exporters or local console export."""
    global _configured
    if _configured:
        return

    from google.adk.telemetry.setup import OTelHooks, maybe_set_otel_providers
    from opentelemetry.sdk.resources import Resource

    hooks: list[OTelHooks] = []
    if settings.otel_to_cloud:
        from google.adk.telemetry.google_cloud import get_gcp_exporters

        hooks.append(
            get_gcp_exporters(
                enable_cloud_tracing=True,
                enable_cloud_metrics=True,
                enable_cloud_logging=False,  # Structured JSON logs flow via stdout.
            )
        )
        logger.info(
            "Enabled OpenTelemetry export to Google Cloud Trace and Monitoring.",
            extra={"event_type": "telemetry_configured", "destination": "gcp"},
        )
    elif settings.otel_console_export:
        from opentelemetry.sdk.trace.export import ConsoleSpanExporter, SimpleSpanProcessor

        hooks.append(
            OTelHooks(span_processors=[SimpleSpanProcessor(ConsoleSpanExporter())])
        )
        logger.info(
            "Enabled OpenTelemetry console span export for local debugging.",
            extra={"event_type": "telemetry_configured", "destination": "console"},
        )

    resource = Resource.create({"service.name": settings.app_name})
    maybe_set_otel_providers(otel_hooks_to_setup=hooks, otel_resource=resource)
    _configured = True


def get_tracer(name: str) -> Any:
    """Returns an OpenTelemetry tracer for creating custom child spans."""
    from opentelemetry import trace

    return trace.get_tracer(name)
