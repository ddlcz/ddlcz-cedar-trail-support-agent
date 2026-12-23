"""Strict Pydantic v2 input/output schemas for tools and structured sub-agents."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

ORDER_ID_PATTERN = r"^ORD-\d{4,10}$"

OrderStatus = Literal["pending", "shipped", "delivered", "cancelled", "refunded"]
RefundReason = Literal[
    "damaged_item",
    "wrong_item",
    "fit_or_size",
    "arrived_late",
    "changed_mind",
]
TicketCategory = Literal["billing", "damaged_goods", "shipping", "warranty", "other"]
TicketPriority = Literal["low", "medium", "high"]
PolicyTopic = Literal["returns", "refunds", "shipping", "warranty", "cancellations"]


class StrictModel(BaseModel):
    """Base model that forbids unexpected keys and strips surrounding whitespace."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class ToolErrorResponse(StrictModel):
    """Guided error response returned to the LLM instead of raising raw exceptions."""

    status: Literal["error"] = "error"
    error_code: str = Field(description="Machine-readable error category.")
    message: str = Field(description="Concise description of what failed.")
    recovery_instructions: str = Field(
        description="Actionable next step the agent should take to recover."
    )


class LookupOrderInput(StrictModel):
    """Input payload for looking up a synthetic customer order."""

    order_id: str = Field(
        pattern=ORDER_ID_PATTERN,
        description="Order identifier formatted as ORD- followed by 4-10 digits (e.g., ORD-1001).",
    )


class OrderSummary(StrictModel):
    """Serialized view of a synthetic order (excludes sensitive payment details)."""

    order_id: str
    customer_first_name: str
    item_name: str
    quantity: int = Field(ge=1)
    total_usd: float = Field(gt=0)
    status: OrderStatus
    order_date: str
    carrier: str | None = None
    tracking_number: str | None = None
    days_since_delivery: int | None = Field(default=None, ge=0)
    refunded_amount_usd: float = Field(default=0.0, ge=0.0)


class LookupOrderOutput(StrictModel):
    """Successful response from `lookup_customer_order_status`."""

    status: Literal["success"] = "success"
    order: OrderSummary


class SearchPolicyInput(StrictModel):
    """Input payload for querying Cedar Trail Outfitters store policies."""

    query: str = Field(
        min_length=2,
        max_length=200,
        description="Natural-language policy question or keyword phrase.",
    )
    topic: PolicyTopic | None = Field(
        default=None,
        description="Optional category filter to narrow policy lookup.",
    )


class PolicySnippet(StrictModel):
    """Single policy document section returned by search."""

    policy_id: str
    topic: PolicyTopic
    title: str
    summary: str
    details: str


class SearchPolicyOutput(StrictModel):
    """Successful response from `search_store_return_policy`."""

    status: Literal["success"] = "success"
    matches: list[PolicySnippet]


class IssueRefundInput(StrictModel):
    """Input payload for issuing a partial or full refund against an order."""

    order_id: str = Field(
        pattern=ORDER_ID_PATTERN,
        description="Order identifier formatted as ORD-XXXX.",
    )
    refund_amount_usd: float = Field(
        gt=0,
        le=5000.0,
        description="Requested refund amount in USD (must not exceed remaining refundable balance).",
    )
    reason: RefundReason = Field(description="Standardized reason for the refund.")


class IssueRefundOutput(StrictModel):
    """Successful response from `issue_customer_order_refund`."""

    status: Literal["success"] = "success"
    refund_id: str
    order_id: str
    refunded_amount_usd: float = Field(gt=0)
    remaining_balance_usd: float = Field(ge=0)
    order_status: OrderStatus
    estimated_arrival_business_days: int = Field(default=5, ge=1)


class CancelOrderInput(StrictModel):
    """Input payload for cancelling an unshipped order."""

    order_id: str = Field(
        pattern=ORDER_ID_PATTERN,
        description="Order identifier formatted as ORD-XXXX.",
    )
    reason: str = Field(
        min_length=3,
        max_length=240,
        description="Short explanation for the cancellation.",
    )


class CancelOrderOutput(StrictModel):
    """Successful response from `cancel_pending_customer_order`."""

    status: Literal["success"] = "success"
    order_id: str
    previous_status: OrderStatus
    new_status: Literal["cancelled"] = "cancelled"
    refund_initiated_usd: float = Field(ge=0)


class CreateEscalationTicketInput(StrictModel):
    """Input payload for opening a specialist escalation ticket."""

    order_id: str | None = Field(
        default=None,
        pattern=ORDER_ID_PATTERN,
        description="Optional related order identifier (ORD-XXXX).",
    )
    category: TicketCategory = Field(description="Escalation queue category.")
    priority: TicketPriority = Field(description="Urgency level based on customer impact.")
    summary: str = Field(
        min_length=10,
        max_length=500,
        description="Concise, PII-free summary of the issue and steps already taken.",
    )


class CreateEscalationTicketOutput(StrictModel):
    """Successful response from `create_support_escalation_ticket`."""

    status: Literal["success"] = "success"
    ticket_id: str
    category: TicketCategory
    priority: TicketPriority
    sla_hours: int = Field(ge=1)


class RefundEligibilityRequest(StrictModel):
    """Structured `input_schema` for the `refund_eligibility_assessor` sub-agent."""

    order_id: str = Field(pattern=ORDER_ID_PATTERN)
    order_status: OrderStatus
    order_total_usd: float = Field(gt=0)
    already_refunded_usd: float = Field(default=0.0, ge=0.0)
    requested_refund_usd: float = Field(gt=0)
    days_since_delivery: int | None = Field(default=None, ge=0)
    reason: RefundReason


class RefundEligibilityDecision(StrictModel):
    """Structured `output_schema` returned by `refund_eligibility_assessor`."""

    eligible: bool = Field(description="Whether the refund complies with store policy.")
    recommended_action: Literal[
        "approve_refund",
        "escalate_for_exception",
        "offer_warranty_claim",
        "deny_politely",
    ]
    requires_human_confirmation: bool = Field(
        description="True when requested_refund_usd exceeds the automated approval threshold."
    )
    max_eligible_usd: float = Field(ge=0.0)
    policy_rationale: str = Field(
        min_length=10,
        max_length=400,
        description="Short explanation referencing the applicable synthetic store policy rule.",
    )


def export_tool_json_schemas() -> dict[str, dict[str, Any]]:
    """Returns JSON Schema definitions for all tool input and output contracts."""
    models: dict[str, type[BaseModel]] = {
        "lookup_customer_order_status.input": LookupOrderInput,
        "lookup_customer_order_status.output": LookupOrderOutput,
        "search_store_return_policy.input": SearchPolicyInput,
        "search_store_return_policy.output": SearchPolicyOutput,
        "issue_customer_order_refund.input": IssueRefundInput,
        "issue_customer_order_refund.output": IssueRefundOutput,
        "cancel_pending_customer_order.input": CancelOrderInput,
        "cancel_pending_customer_order.output": CancelOrderOutput,
        "create_support_escalation_ticket.input": CreateEscalationTicketInput,
        "create_support_escalation_ticket.output": CreateEscalationTicketOutput,
        "tool_error": ToolErrorResponse,
    }
    return {name: model.model_json_schema() for name, model in models.items()}
