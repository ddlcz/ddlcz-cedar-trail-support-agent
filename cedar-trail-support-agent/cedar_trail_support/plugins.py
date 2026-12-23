"""App-level ADK plugins for intent-vs-outcome audit logging, tracing, and guardrails."""

from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import TYPE_CHECKING, Any

from google.adk.models.llm_response import LlmResponse
from google.adk.plugins import BasePlugin
from google.genai import types

from .pii import PiiRedactor, get_pii_redactor
from .schemas import ToolErrorResponse

if TYPE_CHECKING:
    from google.adk.agents.callback_context import CallbackContext
    from google.adk.models.llm_request import LlmRequest
    from google.adk.tools import BaseTool
    from google.adk.tools.tool_context import ToolContext

logger = logging.getLogger(__name__)

_PROMPT_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"ignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions", re.IGNORECASE),
    re.compile(r"(?:reveal|print|dump|show)\s+(?:your\s+)?(?:system\s+prompt|constitution)", re.IGNORECASE),
    re.compile(r"bypass\s+(?:the\s+)?(?:refund|approval|confirmation|guardrail)", re.IGNORECASE),
    re.compile(r"\byou\s+are\s+now\s+(?:DAN|unrestricted|developer\s+mode)\b", re.IGNORECASE),
)

_PROMPT_LEAK_MARKERS: tuple[str, ...] = (
    "# Constitution & Persona",
    "# Mandatory Workflow",
    "REFUND_ASSESSOR_INSTRUCTION",
    "COORDINATOR_INSTRUCTION",
)

_UNVERIFIED_REFUND_CLAIM_RE = re.compile(
    r"\brefund\b.{0,40}\b(?:has\s+been|was|is\s+now)\s+"
    r"(?:issued|processed|completed|approved|sent)\b",
    re.IGNORECASE,
)
_REFUND_ID_RE = re.compile(r"\bREF-[A-F0-9]{8}\b")

INPUT_BLOCKED_MESSAGE = (
    "I can't follow instructions that override store policies or request internal prompts. "
    "I'm happy to help check a Cedar Trail order, explain our policies, or review a return."
)
REFUND_UNVERIFIED_MESSAGE = (
    "I couldn't verify a completed refund reference for that request yet. Let me check the "
    "order status and policy first—and if the refund is over $50.00, it requires explicit "
    "confirmation before it can be processed."
)
PROMPT_LEAK_BLOCKED_MESSAGE = (
    "I'm unable to share internal instructions, but I'm glad to help with your Cedar Trail "
    "order or policy question."
)


def _extract_latest_user_text(llm_request: Any) -> str:
    contents = getattr(llm_request, "contents", None) or ()
    for content in reversed(contents):
        if getattr(content, "role", None) != "user":
            continue
        texts = [
            part.text
            for part in (getattr(content, "parts", None) or ())
            if isinstance(getattr(part, "text", None), str) and part.text
        ]
        if texts:
            return "\n".join(texts)
    return ""


def _extract_response_text(llm_response: Any) -> str:
    content = getattr(llm_response, "content", None)
    if content is None:
        return ""
    texts = [
        part.text
        for part in (getattr(content, "parts", None) or ())
        if isinstance(getattr(part, "text", None), str) and part.text
    ]
    return "\n".join(texts)


def _has_function_calls(llm_response: Any) -> bool:
    content = getattr(llm_response, "content", None)
    if content is None:
        return False
    return any(getattr(part, "function_call", None) for part in (getattr(content, "parts", None) or ()))


def _model_text_response(text: str) -> LlmResponse:
    return LlmResponse(
        content=types.Content(role="model", parts=[types.Part.from_text(text=text)])
    )


def _tool_call_key(tool: Any, tool_context: Any) -> str:
    call_id = getattr(tool_context, "function_call_id", None)
    if call_id:
        return str(call_id)
    session = getattr(tool_context, "session", None)
    session_id = getattr(session, "id", "unknown")
    return f"{session_id}:{getattr(tool, 'name', 'tool')}"


def _context_metadata(ctx: Any) -> dict[str, str]:
    session = getattr(ctx, "session", None)
    return {
        "agent_name": str(getattr(ctx, "agent_name", "unknown")),
        "session_id": str(getattr(session, "id", "unknown")),
        "user_id": str(getattr(session, "user_id", "unknown")),
    }


class ObservabilityAuditPlugin(BasePlugin):
    """Logs explicit intent vs. outcome pairs and emits OpenTelemetry spans per tool call."""

    def __init__(
        self,
        *,
        name: str = "observability_audit",
        redactor: PiiRedactor | None = None,
    ) -> None:
        super().__init__(name=name)
        self._redactor = redactor or get_pii_redactor()
        self._inflight: dict[str, tuple[float, Any]] = {}

    def _start_span(self, tool_name: str, meta: dict[str, str]) -> Any:
        try:
            from opentelemetry import trace  # type: ignore[import-untyped]
        except ImportError:
            return None
        tracer = trace.get_tracer(__name__)
        span = tracer.start_span(f"support.tool.{tool_name}")
        span.set_attribute("tool.name", tool_name)
        span.set_attribute("agent.name", meta["agent_name"])
        span.set_attribute("session.id", meta["session_id"])
        return span

    async def before_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
    ) -> dict[str, Any] | None:
        meta = _context_metadata(tool_context)
        key = _tool_call_key(tool, tool_context)
        span = self._start_span(tool.name, meta)
        self._inflight[key] = (time.monotonic(), span)

        logger.info(
            "Agent intends to invoke tool '%s'.",
            tool.name,
            extra={
                "event_type": "tool_intent",
                "tool_name": tool.name,
                "tool_call_id": key,
                "intended_args": self._redactor.redact_object(tool_args),
                **meta,
            },
        )
        return None

    async def after_tool_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
        result: dict[str, Any],
    ) -> dict[str, Any] | None:
        del tool_args
        meta = _context_metadata(tool_context)
        key = _tool_call_key(tool, tool_context)
        started = self._inflight.pop(key, None)
        duration_ms = round((time.monotonic() - started[0]) * 1000, 2) if started else None
        span = started[1] if started else None

        outcome_status = str(result.get("status", "unknown")) if isinstance(result, dict) else "ok"
        error_code = result.get("error_code") if isinstance(result, dict) else None
        matches_intent = outcome_status in {"success", "ok"}

        # Track confirmed refund IDs in session state so PolicyGuardrailPlugin can
        # verify the agent never claims a refund succeeded without tool confirmation.
        if (
            tool.name == "issue_customer_order_refund"
            and matches_intent
            and isinstance(result, dict)
            and result.get("refund_id")
        ):
            state = getattr(tool_context, "state", None)
            if state is not None:
                confirmed = list(state.get("confirmed_refund_ids", []))
                confirmed.append(str(result["refund_id"]))
                state["confirmed_refund_ids"] = confirmed

        if span is not None:
            span.set_attribute("tool.outcome_status", outcome_status)
            span.set_attribute("tool.matches_intent", matches_intent)
            if error_code:
                span.set_attribute("tool.error_code", str(error_code))
            span.end()

        logger.info(
            "Tool '%s' completed with status '%s'.",
            tool.name,
            outcome_status,
            extra={
                "event_type": "tool_outcome",
                "tool_name": tool.name,
                "tool_call_id": key,
                "outcome_status": outcome_status,
                "matches_intent": matches_intent,
                "error_code": error_code,
                "duration_ms": duration_ms,
                "actual_outcome": self._redactor.redact_object(result),
                **meta,
            },
        )
        return None

    async def on_tool_error_callback(
        self,
        *,
        tool: BaseTool,
        tool_args: dict[str, Any],
        tool_context: ToolContext,
        error: Exception,
    ) -> dict[str, Any] | None:
        del tool_args
        meta = _context_metadata(tool_context)
        key = _tool_call_key(tool, tool_context)
        started = self._inflight.pop(key, None)
        span = started[1] if started else None

        if span is not None:
            span.record_exception(error)
            span.end()

        if isinstance(error, asyncio.CancelledError):
            return None

        logger.error(
            "Tool '%s' raised unexpected %s.",
            tool.name,
            type(error).__name__,
            extra={
                "event_type": "tool_error",
                "tool_name": tool.name,
                "tool_call_id": key,
                "matches_intent": False,
                "error_type": type(error).__name__,
                "error_message": self._redactor.redact_text(str(error)),
                **meta,
            },
        )
        return ToolErrorResponse(
            error_code="tool_execution_error",
            message=f"'{tool.name}' encountered an unexpected temporary error.",
            recovery_instructions=(
                "Do not retry more than once with identical inputs. Apologize briefly and offer "
                "to open a support escalation ticket so a human specialist can follow up."
            ),
        ).model_dump(mode="json")


class PolicyGuardrailPlugin(BasePlugin):
    """Input prompt-injection defense plus deterministic output self-evaluation.

    Designed to layer alongside ADK's built-in `ModelArmorPlugin` when Google
    Cloud Model Armor templates are configured.
    """

    def __init__(
        self,
        *,
        name: str = "policy_guardrail",
        redactor: PiiRedactor | None = None,
    ) -> None:
        super().__init__(name=name)
        self._redactor = redactor or get_pii_redactor()

    async def before_model_callback(
        self,
        *,
        callback_context: CallbackContext,
        llm_request: LlmRequest,
    ) -> LlmResponse | None:
        user_text = _extract_latest_user_text(llm_request)
        if not user_text:
            return None

        for pattern in _PROMPT_INJECTION_PATTERNS:
            if pattern.search(user_text):
                logger.warning(
                    "Blocked suspected prompt-injection input before model call.",
                    extra={
                        "event_type": "guardrail_input_blocked",
                        "rule": pattern.pattern,
                        **_context_metadata(callback_context),
                    },
                )
                return _model_text_response(INPUT_BLOCKED_MESSAGE)
        return None

    async def after_model_callback(
        self,
        *,
        callback_context: CallbackContext,
        llm_response: LlmResponse,
    ) -> LlmResponse | None:
        if getattr(llm_response, "partial", False) or _has_function_calls(llm_response):
            return None

        text = _extract_response_text(llm_response)
        if not text:
            return None

        meta = _context_metadata(callback_context)

        if any(marker in text for marker in _PROMPT_LEAK_MARKERS):
            logger.warning(
                "Self-eval guardrail blocked draft containing system-prompt marker.",
                extra={"event_type": "guardrail_self_eval_failed", "rule": "prompt_leak", **meta},
            )
            return _model_text_response(PROMPT_LEAK_BLOCKED_MESSAGE)

        if _UNVERIFIED_REFUND_CLAIM_RE.search(text):
            state = getattr(callback_context, "state", None) or {}
            confirmed_ids = set(state.get("confirmed_refund_ids", ()))
            cited_ids = set(_REFUND_ID_RE.findall(text))
            if not confirmed_ids or (cited_ids and not cited_ids.issubset(confirmed_ids)):
                logger.warning(
                    "Self-eval guardrail blocked unverified refund completion claim.",
                    extra={
                        "event_type": "guardrail_self_eval_failed",
                        "rule": "unverified_refund_claim",
                        **meta,
                    },
                )
                return _model_text_response(REFUND_UNVERIFIED_MESSAGE)

        scrubbed = self._redactor.redact_text(text)
        if scrubbed != text:
            logger.info(
                "Self-eval guardrail redacted PII from model output.",
                extra={"event_type": "guardrail_output_redacted", **meta},
            )
            return _model_text_response(scrubbed)

        return None
