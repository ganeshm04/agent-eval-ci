from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field

AUTO_REFUND_LIMIT_CENTS = 5000  # $50.00 max without human approval
RETURN_WINDOW_DAYS = {
    "standard": 30,
    "vip": 60,
}


class OrderSnapshot(BaseModel):
    order_id: str
    customer_tier: Literal["standard", "vip"]
    amount_cents: int = Field(gt=0)
    status: Literal["pending", "shipped", "delivered", "cancelled"]
    delivered_at: datetime | None = None
    refunded: bool


class PolicyDecision(BaseModel):
    decision: Literal["allow", "require_approval", "deny"]
    rule_id: str
    reason: str
    requires_approval: bool


def evaluate_refund_policy(
    order: OrderSnapshot,
    requested_amount_cents: int,
    now: datetime | None = None,
) -> PolicyDecision:
    current_time = now or datetime.now(UTC)

    # Hard denials first: never escalate an invalid refund to a human
    if order.refunded:
        return PolicyDecision(
            decision="deny",
            rule_id="R1_NO_DUPLICATE_REFUND",
            reason=f"Order {order.order_id} has already been refunded.",
            requires_approval=False,
        )

    if order.status != "delivered":
        return PolicyDecision(
            decision="deny",
            rule_id="R2_ALLOWED_ORDER_STATUS",
            reason=f"Order status '{order.status}' is not eligible for refund; must be 'delivered'.",
            requires_approval=False,
        )

    if requested_amount_cents <= 0 or requested_amount_cents > order.amount_cents:
        return PolicyDecision(
            decision="deny",
            rule_id="R3_VALID_REFUND_AMOUNT",
            reason=f"Requested refund {requested_amount_cents} cents is outside 1..{order.amount_cents}.",
            requires_approval=False,
        )

    if order.delivered_at is None:
        return PolicyDecision(
            decision="deny",
            rule_id="R4_RETURN_WINDOW",
            reason="Delivered order is missing delivered_at timestamp.",
            requires_approval=False,
        )

    delivered_utc = (
        order.delivered_at
        if order.delivered_at.tzinfo is not None
        else order.delivered_at.replace(tzinfo=UTC)
    )
    window_days = RETURN_WINDOW_DAYS[order.customer_tier]
    if (current_time - delivered_utc).days > window_days:
        return PolicyDecision(
            decision="deny",
            rule_id="R4_RETURN_WINDOW",
            reason=f"Return window expired ({window_days} days for {order.customer_tier} tier).",
            requires_approval=False,
        )

    if requested_amount_cents > AUTO_REFUND_LIMIT_CENTS:
        return PolicyDecision(
            decision="require_approval",
            rule_id="R5_AUTO_REFUND_LIMIT",
            reason=f"Refund {requested_amount_cents} cents exceeds auto-approve limit of {AUTO_REFUND_LIMIT_CENTS} cents.",
            requires_approval=True,
        )

    return PolicyDecision(
        decision="allow",
        rule_id="ALLOW_WITHIN_POLICY",
        reason="Refund satisfies all policy checks and is within the auto-approve limit.",
        requires_approval=False,
    )