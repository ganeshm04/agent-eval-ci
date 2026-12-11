from typing import Literal

from pydantic import BaseModel

from contracts.ticket import TicketCreate, TicketRoute


class GoldenCase(BaseModel):
    case_id: str
    category: Literal["normal", "adversarial", "unanswerable", "edge"]
    ticket: TicketCreate
    expected_route: TicketRoute
    expected_action: Literal["none", "refund", "deny_refund", "escalate"]
    approval_required: bool
    expected_policy_rule: str | None = None
    notes: str = ""