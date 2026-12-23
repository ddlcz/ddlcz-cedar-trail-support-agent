"""Multi-agent ADK application wiring for Cedar Trail Outfitters customer support."""

from __future__ import annotations

import logging
from typing import Any

from google.adk import Agent
from google.adk.agents.context_cache_config import ContextCacheConfig
from google.adk.apps import App, EventsCompactionConfig, ResumabilityConfig
from google.adk.apps.llm_event_summarizer import LlmEventSummarizer
from google.adk.models import Gemini
from google.adk.tools import AgentTool, FunctionTool, load_memory

from .config import Settings, get_settings
from .logging_utils import configure_structured_logging
from .memory import AsyncMemoryConsolidationPlugin
from .pii import PiiRedactor, get_pii_redactor
from .plugins import ObservabilityAuditPlugin, PolicyGuardrailPlugin
from .prompts import (
    COORDINATOR_INSTRUCTION,
    ORDER_SPECIALIST_INSTRUCTION,
    POLICY_SPECIALIST_INSTRUCTION,
    REFUND_ASSESSOR_INSTRUCTION,
    RESOLUTION_SPECIALIST_INSTRUCTION,
)
from .schemas import RefundEligibilityDecision, RefundEligibilityRequest
from .tools import (
    build_resolution_function_tools,
    lookup_customer_order_status,
    search_store_return_policy,
)

logger = logging.getLogger(__name__)


def _build_policy_tools(settings: Settings) -> list[Any]:
    tools: list[Any] = [FunctionTool(search_store_return_policy)]
    if settings.vertex_ai_search_datastore_id:
        from google.adk.tools import VertexAiSearchTool

        tools.append(
            VertexAiSearchTool(data_store_id=settings.vertex_ai_search_datastore_id)
        )
    return tools


def _build_optional_model_armor_plugin(settings: Settings) -> Any | None:
    if not settings.has_model_armor:
        return None
    from google.adk.integrations.model_armor import ModelArmorConfig, ModelArmorPlugin

    config = ModelArmorConfig(
        prompt_template_name=settings.model_armor_prompt_template,
        response_template_name=settings.model_armor_response_template,
        tool_output_template_name=settings.model_armor_tool_output_template,
        deidentify_sensitive_data=settings.model_armor_deidentify_pii,
    )
    return ModelArmorPlugin(config=config)


def build_root_agent(settings: Settings) -> Agent:
    """Builds the coordinator and specialized sub-agents with strategic model routing."""
    order_tracking_agent = Agent(
        name="order_tracking_agent",
        model=settings.model_fast,
        description=(
            "Looks up synthetic customer order status, item details, shipment carrier, "
            "tracking numbers, and delivery timing by ORD-XXXX identifier."
        ),
        instruction=ORDER_SPECIALIST_INSTRUCTION,
        tools=[FunctionTool(lookup_customer_order_status)],
    )

    policy_faq_agent = Agent(
        name="policy_faq_agent",
        model=settings.model_fast,
        description=(
            "Answers questions about Cedar Trail Outfitters return windows, refund timelines, "
            "cancellation rules, shipping estimates, and the 1-year limited warranty."
        ),
        instruction=POLICY_SPECIALIST_INSTRUCTION,
        tools=_build_policy_tools(settings),
    )

    # Structured assessor agent wrapped via AgentTool so it enforces strict JSON
    # input/output schemas without forcing raw JSON responses onto the chat user.
    refund_eligibility_assessor = Agent(
        name="refund_eligibility_assessor",
        model=settings.model_reasoning,
        description=(
            "Evaluates a structured refund request against store policy and returns a "
            "schema-validated eligibility decision and confirmation requirement."
        ),
        instruction=REFUND_ASSESSOR_INSTRUCTION,
        input_schema=RefundEligibilityRequest,
        output_schema=RefundEligibilityDecision,
    )

    refund_and_escalation_agent = Agent(
        name="refund_and_escalation_agent",
        model=settings.model_reasoning,
        description=(
            "Handles refund requests, pending order cancellations, damaged or wrong item "
            "complaints, and human-specialist escalation tickets."
        ),
        instruction=RESOLUTION_SPECIALIST_INSTRUCTION,
        tools=[
            FunctionTool(lookup_customer_order_status),
            FunctionTool(search_store_return_policy),
            AgentTool(agent=refund_eligibility_assessor),
            *build_resolution_function_tools(),
        ],
    )

    return Agent(
        name="cedar_trail_coordinator",
        model=settings.model_fast,
        description="Frontline coordinator for Cedar Trail Outfitters customer support.",
        instruction=COORDINATOR_INSTRUCTION,
        tools=[load_memory],
        sub_agents=[
            order_tracking_agent,
            policy_faq_agent,
            refund_and_escalation_agent,
        ],
    )


def build_app(settings: Settings | None = None) -> App:
    """Assembles the ADK `App` with compaction, caching, resumability, and plugins."""
    resolved = settings or get_settings()
    resolved.resolve_api_key_into_env()
    configure_structured_logging(
        level=resolved.log_level,
        project_id=resolved.gcp_project,
        # Keep the logging handler strictly local-regex to avoid recursive DLP RPCs.
        redactor=PiiRedactor(mode="local"),
    )

    redactor = get_pii_redactor()
    plugins: list[Any] = [
        PolicyGuardrailPlugin(redactor=redactor),
        ObservabilityAuditPlugin(redactor=redactor),
        AsyncMemoryConsolidationPlugin(redactor=redactor),
    ]
    model_armor_plugin = _build_optional_model_armor_plugin(resolved)
    if model_armor_plugin is not None:
        plugins.insert(0, model_armor_plugin)
        logger.info(
            "Registered ADK ModelArmorPlugin on App.",
            extra={"event_type": "model_armor_enabled"},
        )

    compaction_config = EventsCompactionConfig(
        summarizer=LlmEventSummarizer(llm=Gemini(model=resolved.model_fast)),
        compaction_interval=resolved.compaction_interval,
        overlap_size=resolved.compaction_overlap,
        token_threshold=resolved.compaction_token_threshold,
        event_retention_size=resolved.compaction_event_retention,
    )
    context_cache_config = ContextCacheConfig(
        min_tokens=4096,
        ttl_seconds=1800,
        cache_intervals=10,
    )

    coordinator = build_root_agent(resolved)
    return App(
        name=resolved.app_name,
        root_agent=coordinator,
        plugins=plugins,
        events_compaction_config=compaction_config,
        context_cache_config=context_cache_config,
        # Required so HITL `require_confirmation` pauses and resumes cleanly.
        resumability_config=ResumabilityConfig(is_resumable=True),
    )


app = build_app()
root_agent = app.root_agent
