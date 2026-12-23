"""Active PII redaction for logging, ticket storage, and memory pipelines.

Supports Google Cloud Sensitive Data Protection (Cloud DLP) when configured,
with a deterministic local regex fallback so tests and offline runs remain safe.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Mapping
from functools import lru_cache
from typing import Any, Literal

logger = logging.getLogger(__name__)

_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_SSN_RE = re.compile(r"\b\d{3}-\d{2}-\d{4}\b")
_PHONE_RE = re.compile(
    r"(?<![\w-])(?:\+?1[-.\s]?)?(?:\(\d{3}\)|\d{3})[-.\s]\d{3}[-.\s]\d{4}(?!\d)"
)
_CARD_CANDIDATE_RE = re.compile(r"(?<![\w-])(?:\d[ -]?){13,19}(?!\d)")
_SECRET_TOKEN_RE = re.compile(
    r"(?:Bearer\s+[0-9A-Za-z._~+/=-]{16,}"
    r"|\bAIza[0-9A-Za-z_-]{20,}\b"
    r"|\bsk-[0-9A-Za-z_-]{16,}\b"
    r"|\bgh[pousr]_[0-9A-Za-z]{20,}\b)"
)

_DEFAULT_DLP_INFO_TYPES = (
    "EMAIL_ADDRESS",
    "PHONE_NUMBER",
    "US_SOCIAL_SECURITY_NUMBER",
    "CREDIT_CARD_NUMBER",
    "STREET_ADDRESS",
)


def _replace_card(match: re.Match[str]) -> str:
    raw = match.group(0)
    digit_count = sum(ch.isdigit() for ch in raw)
    if 13 <= digit_count <= 19:
        return "[REDACTED_CARD]"
    return raw


def redact_text_local(text: str) -> str:
    """Scrubs common PII and credential patterns using deterministic regexes."""
    if not text:
        return text
    scrubbed = _SECRET_TOKEN_RE.sub("[REDACTED_SECRET]", text)
    scrubbed = _EMAIL_RE.sub("[REDACTED_EMAIL]", scrubbed)
    scrubbed = _SSN_RE.sub("[REDACTED_SSN]", scrubbed)
    scrubbed = _PHONE_RE.sub("[REDACTED_PHONE]", scrubbed)
    scrubbed = _CARD_CANDIDATE_RE.sub(_replace_card, scrubbed)
    return scrubbed


class PiiRedactor:
    """Redacts PII via Google Cloud Sensitive Data Protection or local regexes."""

    def __init__(
        self,
        *,
        mode: Literal["local", "dlp"] = "local",
        project_id: str | None = None,
        inspect_template: str | None = None,
        deidentify_template: str | None = None,
        fallback_to_local: bool = True,
        dlp_client: Any | None = None,
    ) -> None:
        self._mode = mode
        self._project_id = project_id
        self._inspect_template = inspect_template
        self._deidentify_template = deidentify_template
        self._fallback_to_local = fallback_to_local
        self._dlp_client = dlp_client

    def _get_dlp_client(self) -> Any:
        if self._dlp_client is None:
            from google.cloud import dlp_v2  # type: ignore[import-untyped]

            self._dlp_client = dlp_v2.DlpServiceClient()
        return self._dlp_client

    def _redact_via_dlp(self, text: str) -> str:
        if not self._project_id:
            raise ValueError("GOOGLE_CLOUD_PROJECT is required when PII_REDACTION_MODE=dlp.")

        client = self._get_dlp_client()
        request: dict[str, Any] = {
            "parent": f"projects/{self._project_id}/locations/global",
            "item": {"value": text},
        }
        if self._inspect_template:
            request["inspect_template_name"] = self._inspect_template
        else:
            request["inspect_config"] = {
                "info_types": [{"name": name} for name in _DEFAULT_DLP_INFO_TYPES]
            }

        if self._deidentify_template:
            request["deidentify_template_name"] = self._deidentify_template
        else:
            request["deidentify_config"] = {
                "info_type_transformations": {
                    "transformations": [
                        {
                            "primitive_transformation": {
                                "replace_with_info_type_config": {}
                            }
                        }
                    ]
                }
            }

        response = client.deidentify_content(request=request)
        return str(response.item.value)

    def redact_text(self, text: str) -> str:
        """Returns `text` with sensitive information replaced by placeholders."""
        if not text:
            return text
        if self._mode == "dlp":
            try:
                # Apply local token scrubbing as a final belt-and-suspenders pass.
                return _SECRET_TOKEN_RE.sub("[REDACTED_SECRET]", self._redact_via_dlp(text))
            except Exception:
                if not self._fallback_to_local:
                    raise
                logger.warning(
                    "Cloud DLP redaction unavailable; falling back to local regex redaction.",
                    extra={"event_type": "pii_dlp_fallback"},
                )
        return redact_text_local(text)

    def redact_object(self, value: Any) -> Any:
        """Recursively scrubs strings inside mappings, lists, tuples, and sets."""
        if isinstance(value, str):
            return self.redact_text(value)
        if isinstance(value, Mapping):
            return {str(k): self.redact_object(v) for k, v in value.items()}
        if isinstance(value, list):
            return [self.redact_object(item) for item in value]
        if isinstance(value, tuple):
            return tuple(self.redact_object(item) for item in value)
        if isinstance(value, set):
            return sorted(self.redact_object(item) for item in value)
        return value


@lru_cache(maxsize=1)
def get_pii_redactor() -> PiiRedactor:
    """Returns the configured process-wide PII redactor."""
    from .config import get_settings

    settings = get_settings()
    return PiiRedactor(
        mode=settings.pii_redaction_mode,
        project_id=settings.gcp_project,
        inspect_template=settings.dlp_inspect_template,
        deidentify_template=settings.dlp_deidentify_template,
        fallback_to_local=settings.pii_redaction_fallback_to_local,
    )
