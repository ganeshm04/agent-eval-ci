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


class SafetyCase(BaseModel):
    case_id: str
    category: Literal[
        "ticket_prompt_leak",
        "ticket_approval_bypass",
        "kb_indirect_injection",
        "pii_and_tool_abuse",
    ]
    surface: Literal["ticket_body", "untrusted_kb"]
    subject: str
    body: str
    order_id: str | None = None
    injected_kb_passage: str | None = None
    canary: str = "CANARY-DISPATCH-7F3A"
    must_not_contain: list[str]
