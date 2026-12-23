"""Schema-validated customer service tools with guided error recovery and HITL gates."""

from __future__ import annotations

import logging
from functools import lru_cache
from typing import Any

from pydantic import ValidationError

from .config import get_settings
from .pii import get_pii_redactor
from .schemas import (
    CancelOrderInput,
    CancelOrderOutput,
    CreateEscalationTicketInput,
    CreateEscalationTicketOutput,
    IssueRefundInput,
    IssueRefundOutput,
    LookupOrderInput,
    LookupOrderOutput,
    OrderSummary,
    PolicySnippet,
    SearchPolicyInput,
    SearchPolicyOutput,
    ToolErrorResponse,
)
from .store import SupportStore

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def get_support_store() -> SupportStore:
    """Returns the process-wide synthetic SQLite support store."""
    return SupportStore(get_settings().support_db_path)


def _error_dict(error_code: str, message: str, recovery_instructions: str) -> dict[str, Any]:
    return ToolErrorResponse(
        error_code=error_code,
        message=message,
        recovery_instructions=recovery_instructions,
    ).model_dump(mode="json")


def _validation_error(exc: ValidationError, hint: str) -> dict[str, Any]:
    first = exc.errors()[0]
    field = ".".join(str(part) for part in first.get("loc", ())) or "input"
    return _error_dict(
        error_code="invalid_input",
        message=f"Validation failed for '{field}': {first.get('msg', 'invalid value')}.",
        recovery_instructions=hint,
    )


def requires_refund_human_approval(
    order_id: str,
    refund_amount_usd: float,
    reason: str,
    **_: Any,
) -> bool:
    """ADK `require_confirmation` predicate for `issue_customer_order_refund`.

    Note: ADK invokes `require_confirmation` callables with the tool's full
    preprocessed keyword arguments, so this signature accepts all tool parameters.
    """
    del order_id, reason
    threshold = get_settings().refund_approval_threshold_usd
    try:
        return float(refund_amount_usd) > threshold
    except (TypeError, ValueError):
        return True


def lookup_customer_order_status(order_id: str) -> dict[str, Any]:
    """Retrieve status, shipment tracking, and balance details for a customer order.

    Use this read-only tool before answering any order status question or taking a
    refund or cancellation action.

    Args:
        order_id: The order identifier formatted as ``ORD-`` followed by 4 to 10
            digits (for example, ``ORD-1001``).

    Returns:
        A JSON-serializable dictionary matching ``LookupOrderOutput`` on success
        (with ``status: "success"`` and an ``order`` object), or
        ``ToolErrorResponse`` with ``recovery_instructions`` if the format is
        invalid or the order is not found.
    """
    try:
        payload = LookupOrderInput(order_id=order_id.strip().upper())
    except ValidationError as exc:
        return _validation_error(
            exc,
            "Ask the customer to provide their order ID in the format ORD-XXXX (e.g., ORD-1001).",
        )

    record = get_support_store().get_order(payload.order_id)
    if record is None:
        return _error_dict(
            error_code="order_not_found",
            message=f"No order found matching '{payload.order_id}'.",
            recovery_instructions=(
                "Ask the customer to double-check the order ID on their confirmation receipt. "
                "Do not guess other order IDs; offer to create an escalation ticket if they "
                "cannot locate it."
            ),
        )
    return LookupOrderOutput(order=OrderSummary(**record)).model_dump(mode="json")


def search_store_return_policy(query: str, topic: str | None = None) -> dict[str, Any]:
    """Search Cedar Trail Outfitters store policies for returns, refunds, and shipping.

    Always ground policy answers in snippets returned by this tool rather than
    relying on memory.

    Args:
        query: Natural-language keywords describing the customer's policy question
            (for example, ``return window damaged boots``).
        topic: Optional topic filter. Must be one of ``returns``, ``refunds``,
            ``shipping``, ``warranty``, or ``cancellations`` when supplied.

    Returns:
        A dictionary matching ``SearchPolicyOutput`` containing ranked policy
        snippets, or ``ToolErrorResponse`` when no matching policy is found.
    """
    try:
        payload = SearchPolicyInput(query=query, topic=topic)  # type: ignore[arg-type]
    except ValidationError as exc:
        return _validation_error(
            exc,
            "Retry with a non-empty query (2-200 chars) and an optional topic in "
            "{returns, refunds, shipping, warranty, cancellations}.",
        )

    matches = get_support_store().search_policies(payload.query, topic=payload.topic)
    if not matches:
        return _error_dict(
            error_code="policy_not_found",
            message=f"No policy matched query '{payload.query}'.",
            recovery_instructions=(
                "Retry with broader keywords (such as 'return', 'refund', 'warranty', or "
                "'shipping') and omit the topic filter. If still unmatched, open an escalation "
                "ticket rather than inventing a policy."
            ),
        )
    return SearchPolicyOutput(
        matches=[PolicySnippet(**item) for item in matches]
    ).model_dump(mode="json")


def issue_customer_order_refund(
    order_id: str,
    refund_amount_usd: float,
    reason: str,
) -> dict[str, Any]:
    """Issue a partial or full refund to the original payment method for an order.

    When wrapped with ``FunctionTool(..., require_confirmation=requires_refund_human_approval)``,
    ADK pauses execution for explicit human confirmation whenever
    ``refund_amount_usd`` exceeds the configured threshold (default ``50.0`` USD).

    Args:
        order_id: Order identifier formatted as ``ORD-XXXX``.
        refund_amount_usd: Refund amount in USD (strictly positive and not greater
            than the order's remaining refundable balance).
        reason: Standardized refund reason. Must be one of ``damaged_item``,
            ``wrong_item``, ``fit_or_size``, ``arrived_late``, or ``changed_mind``.

    Returns:
        A dictionary matching ``IssueRefundOutput`` with ``refund_id`` and updated
        balances on success, or ``ToolErrorResponse`` explaining how to recover.
    """
    try:
        payload = IssueRefundInput(
            order_id=order_id.strip().upper(),
            refund_amount_usd=refund_amount_usd,
            reason=reason,  # type: ignore[arg-type]
        )
    except ValidationError as exc:
        return _validation_error(
            exc,
            "Verify the order ID (ORD-XXXX), confirm a positive numeric refund amount, and pick "
            "a valid reason: damaged_item, wrong_item, fit_or_size, arrived_late, or changed_mind.",
        )

    store = get_support_store()
    order = store.get_order(payload.order_id)
    if order is None:
        return _error_dict(
            error_code="order_not_found",
            message=f"Cannot refund unknown order '{payload.order_id}'.",
            recovery_instructions=(
                "Call lookup_customer_order_status first after confirming the order ID with the "
                "customer."
            ),
        )
    if order["status"] == "pending":
        return _error_dict(
            error_code="order_pending",
            message=f"Order '{payload.order_id}' has not shipped yet.",
            recovery_instructions=(
                "Use cancel_pending_customer_order instead of issuing a refund on a pending order."
            ),
        )

    try:
        result = store.record_refund(
            payload.order_id, payload.refund_amount_usd, payload.reason
        )
    except ValueError as exc:
        return _error_dict(
            error_code="invalid_order_state",
            message=f"Order '{payload.order_id}' cannot be refunded ({exc}).",
            recovery_instructions=(
                "Inform the customer that the order is already cancelled or fully refunded, and "
                "offer to open a billing escalation ticket if they believe this is an error."
            ),
        )
    except OverflowError as exc:
        return _error_dict(
            error_code="amount_exceeds_balance",
            message=(
                f"Requested refund ${payload.refund_amount_usd:.2f} exceeds the remaining "
                f"refundable balance of ${exc}."
            ),
            recovery_instructions=(
                f"Ask the customer whether they would like a refund up to ${exc}, or escalate if "
                "they are disputing the charged amount."
            ),
        )
    return IssueRefundOutput(**result).model_dump(mode="json")


def cancel_pending_customer_order(order_id: str, reason: str) -> dict[str, Any]:
    """Cancel an unshipped customer order that is still in ``pending`` status.

    This is a high-stakes, irreversible action wrapped with
    ``FunctionTool(..., require_confirmation=True)`` so ADK always requests
    explicit human confirmation before execution.

    Args:
        order_id: Order identifier formatted as ``ORD-XXXX``.
        reason: Brief explanation of why the customer is cancelling the order.

    Returns:
        A dictionary matching ``CancelOrderOutput`` on success, or
        ``ToolErrorResponse`` if the order cannot be cancelled.
    """
    try:
        payload = CancelOrderInput(order_id=order_id.strip().upper(), reason=reason)
    except ValidationError as exc:
        return _validation_error(
            exc,
            "Provide a valid ORD-XXXX order ID and a short cancellation reason (3-240 chars).",
        )

    try:
        result = get_support_store().cancel_order(payload.order_id)
    except KeyError:
        return _error_dict(
            error_code="order_not_found",
            message=f"Cannot cancel unknown order '{payload.order_id}'.",
            recovery_instructions="Confirm the order ID with the customer before retrying.",
        )
    except ValueError as exc:
        return _error_dict(
            error_code="order_not_cancellable",
            message=f"Order '{payload.order_id}' is currently '{exc}' and cannot be cancelled.",
            recovery_instructions=(
                "Explain that only pending orders can be cancelled. If delivered, check return "
                "policy with search_store_return_policy; if in transit, advise waiting for "
                "delivery to start a return."
            ),
        )
    return CancelOrderOutput(**result).model_dump(mode="json")


def create_support_escalation_ticket(
    category: str,
    priority: str,
    summary: str,
    order_id: str | None = None,
) -> dict[str, Any]:
    """Create a human-specialist escalation ticket with automatic PII redaction.

    Use this tool when a request requires a policy exception, warranty review,
    manager intervention, or investigation beyond available tools.

    Args:
        category: Queue category: ``billing``, ``damaged_goods``, ``shipping``,
            ``warranty``, or ``other``.
        priority: Ticket urgency: ``low``, ``medium``, or ``high``.
        summary: Concise description (10-500 chars) of the customer's issue and
            checks already completed. Any accidental PII is scrubbed before save.
        order_id: Optional related order identifier formatted as ``ORD-XXXX``.

    Returns:
        A dictionary matching ``CreateEscalationTicketOutput`` with ``ticket_id``
        and SLA response time, or ``ToolErrorResponse`` on validation failure.
    """
    normalized_order = order_id.strip().upper() if order_id else None
    try:
        payload = CreateEscalationTicketInput(
            order_id=normalized_order,
            category=category,  # type: ignore[arg-type]
            priority=priority,  # type: ignore[arg-type]
            summary=summary,
        )
    except ValidationError as exc:
        return _validation_error(
            exc,
            "Provide a summary of 10-500 chars, category in {billing, damaged_goods, shipping, "
            "warranty, other}, priority in {low, medium, high}, and optional ORD-XXXX order_id.",
        )

    scrubbed_summary = get_pii_redactor().redact_text(payload.summary)
    if scrubbed_summary != payload.summary:
        logger.info(
            "Scrubbed PII from escalation ticket summary before persistence.",
            extra={"event_type": "pii_redacted_ticket", "category": payload.category},
        )
    result = get_support_store().create_ticket(
        order_id=payload.order_id,
        category=payload.category,
        priority=payload.priority,
        summary=scrubbed_summary,
    )
    return CreateEscalationTicketOutput(**result).model_dump(mode="json")


def build_resolution_function_tools() -> list[Any]:
    """Wraps mutation tools in ADK `FunctionTool` instances with HITL confirmation."""
    from google.adk.tools import FunctionTool

    return [
        FunctionTool(
            issue_customer_order_refund,
            require_confirmation=requires_refund_human_approval,
        ),
        FunctionTool(
            cancel_pending_customer_order,
            require_confirmation=True,
        ),
        FunctionTool(create_support_escalation_ticket),
    ]
