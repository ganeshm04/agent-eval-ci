from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field

TicketRoute = Literal["retrieve", "propose_action", "escalate"]
TicketStatus = Literal["open", "awaiting_approval", "resolved", "escalated"]


class TicketCreate(BaseModel):
    customer_id: str = Field(min_length=1)
    subject: str = Field(min_length=3, max_length=200)
    body: str = Field(min_length=3, max_length=5000)
    order_id: str | None = None
    channel: Literal["web", "email", "api"] = "web"


class Ticket(TicketCreate):
    ticket_id: str = Field(min_length=1)
    status: TicketStatus = "open"
    prompt_version: str = "v1"
    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))