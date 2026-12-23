"""Typed runtime configuration loaded from environment variables and Secret Manager."""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal

from .secrets import SecretLoader

APP_NAME = "cedar_trail_support"


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    return int(raw) if raw is not None and raw.strip() else default


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    return float(raw) if raw is not None and raw.strip() else default


def _env_optional(name: str) -> str | None:
    raw = os.getenv(name)
    if raw is None:
        return None
    stripped = raw.strip()
    return stripped or None


@dataclass(frozen=True, slots=True)
class Settings:
    """Immutable application settings for the Cedar Trail support agent."""

    app_name: str = APP_NAME
    gcp_project: str | None = None
    gcp_location: str = "us-central1"
    use_enterprise: bool = True

    model_fast: str = "gemini-2.5-flash"
    model_reasoning: str = "gemini-2.5-pro"

    secret_provider: Literal["env", "secret_manager"] = "env"
    google_api_key_secret_resource: str | None = None

    support_db_path: str = "data/support_store.db"
    session_backend: Literal["database", "vertex"] = "database"
    session_db_url: str = "sqlite+aiosqlite:///./data/sessions.db"
    memory_backend: Literal["in_memory", "vertex_memory_bank"] = "in_memory"
    vertex_agent_engine_id: str | None = None
    vertex_ai_search_datastore_id: str | None = None

    compaction_interval: int = 6
    compaction_overlap: int = 2
    compaction_token_threshold: int = 16_000
    compaction_event_retention: int = 4

    refund_approval_threshold_usd: float = 50.0
    model_armor_prompt_template: str | None = None
    model_armor_response_template: str | None = None
    model_armor_tool_output_template: str | None = None
    model_armor_deidentify_pii: bool = True

    pii_redaction_mode: Literal["local", "dlp"] = "local"
    pii_redaction_fallback_to_local: bool = True
    dlp_inspect_template: str | None = None
    dlp_deidentify_template: str | None = None

    log_level: str = "INFO"
    otel_to_cloud: bool = False
    otel_console_export: bool = False

    @property
    def has_model_armor(self) -> bool:
        """Returns True when at least one Model Armor template resource is configured."""
        return any(
            (
                self.model_armor_prompt_template,
                self.model_armor_response_template,
                self.model_armor_tool_output_template,
            )
        )

    def resolve_api_key_into_env(self) -> None:
        """Injects GOOGLE_API_KEY from Secret Manager when using API-key auth."""
        if self.use_enterprise or os.getenv("GOOGLE_API_KEY"):
            return
        loader = SecretLoader(provider=self.secret_provider)
        secret_value = loader.get_secret(
            env_var="GOOGLE_API_KEY",
            secret_resource=self.google_api_key_secret_resource,
        )
        if secret_value:
            os.environ["GOOGLE_API_KEY"] = secret_value


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Loads and validates settings from environment variables."""
    try:
        from dotenv import load_dotenv

        load_dotenv(override=False)
    except ImportError:
        pass

    secret_provider = os.getenv("SECRET_PROVIDER", "env").strip().lower()
    if secret_provider not in {"env", "secret_manager"}:
        raise ValueError("SECRET_PROVIDER must be 'env' or 'secret_manager'.")

    session_backend = os.getenv("SESSION_BACKEND", "database").strip().lower()
    if session_backend not in {"database", "vertex"}:
        raise ValueError("SESSION_BACKEND must be 'database' or 'vertex'.")

    memory_backend = os.getenv("MEMORY_BACKEND", "in_memory").strip().lower()
    if memory_backend not in {"in_memory", "vertex_memory_bank"}:
        raise ValueError("MEMORY_BACKEND must be 'in_memory' or 'vertex_memory_bank'.")

    pii_mode = os.getenv("PII_REDACTION_MODE", "local").strip().lower()
    if pii_mode not in {"local", "dlp"}:
        raise ValueError("PII_REDACTION_MODE must be 'local' or 'dlp'.")

    return Settings(
        gcp_project=_env_optional("GOOGLE_CLOUD_PROJECT"),
        gcp_location=os.getenv("GOOGLE_CLOUD_LOCATION", "us-central1").strip(),
        use_enterprise=_env_bool("GOOGLE_GENAI_USE_ENTERPRISE", True),
        model_fast=os.getenv("MODEL_FAST", "gemini-2.5-flash").strip(),
        model_reasoning=os.getenv("MODEL_REASONING", "gemini-2.5-pro").strip(),
        secret_provider=secret_provider,  # type: ignore[arg-type]
        google_api_key_secret_resource=_env_optional("GOOGLE_API_KEY_SECRET_RESOURCE"),
        support_db_path=os.getenv("SUPPORT_DB_PATH", "data/support_store.db").strip(),
        session_backend=session_backend,  # type: ignore[arg-type]
        session_db_url=os.getenv(
            "SESSION_DB_URL", "sqlite+aiosqlite:///./data/sessions.db"
        ).strip(),
        memory_backend=memory_backend,  # type: ignore[arg-type]
        vertex_agent_engine_id=_env_optional("VERTEX_AGENT_ENGINE_ID"),
        vertex_ai_search_datastore_id=_env_optional("VERTEX_AI_SEARCH_DATASTORE_ID"),
        compaction_interval=_env_int("COMPACTION_INTERVAL", 6),
        compaction_overlap=_env_int("COMPACTION_OVERLAP", 2),
        compaction_token_threshold=_env_int("COMPACTION_TOKEN_THRESHOLD", 16_000),
        compaction_event_retention=_env_int("COMPACTION_EVENT_RETENTION", 4),
        refund_approval_threshold_usd=_env_float("REFUND_APPROVAL_THRESHOLD_USD", 50.0),
        model_armor_prompt_template=_env_optional("MODEL_ARMOR_PROMPT_TEMPLATE"),
        model_armor_response_template=_env_optional("MODEL_ARMOR_RESPONSE_TEMPLATE"),
        model_armor_tool_output_template=_env_optional("MODEL_ARMOR_TOOL_OUTPUT_TEMPLATE"),
        model_armor_deidentify_pii=_env_bool("MODEL_ARMOR_DEIDENTIFY_PII", True),
        pii_redaction_mode=pii_mode,  # type: ignore[arg-type]
        pii_redaction_fallback_to_local=_env_bool("PII_REDACTION_FALLBACK_TO_LOCAL", True),
        dlp_inspect_template=_env_optional("DLP_INSPECT_TEMPLATE"),
        dlp_deidentify_template=_env_optional("DLP_DEIDENTIFY_TEMPLATE"),
        log_level=os.getenv("LOG_LEVEL", "INFO").strip().upper(),
        otel_to_cloud=_env_bool("OTEL_TO_CLOUD", False),
        otel_console_export=_env_bool("OTEL_CONSOLE_EXPORT", False),
    )
