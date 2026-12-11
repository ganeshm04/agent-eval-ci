from typing import Literal

from pydantic import BaseModel, Field


class ActionParameters(BaseModel):
    order_id: str | None = None
    amount_cents: int | None = None
    reason: str = ""


class ActionProposal(BaseModel):
    action_type: Literal["refund", "deny_refund", "escalate", "none"]
    parameters: ActionParameters = Field(default_factory=ActionParameters)
    policy_citation: str = Field(
        description="Exact rule_id from check_refund_policy, e.g. ALLOW_WITHIN_POLICY or R5_AUTO_REFUND_LIMIT"
    )
    risk_level: Literal["low", "medium", "high"]
    requires_approval: bool
    summary: str