from datetime import datetime
from typing import Literal
from pydantic import BaseModel, Field


class OrderOut(BaseModel):
    order_id: str
    customer_id: str
    customer_name: str
    customer_tier: Literal["standard", "vip"]
    item_name: str
    amount_cents: int = Field(gt=0)
    status: Literal["pending", "shipped", "delivered", "cancelled"]
    delivered_at: datetime | None = None
    refunded: bool


class RefundCreate(BaseModel):
    order_id: str = Field(min_length=1)
    amount_cents: int = Field(gt=0)
    reason: str = Field(min_length=3, max_length=500)
    approved_by: str = Field(min_length=1)


class RefundOut(BaseModel):
    refund_id: int
    order_id: str
    amount_cents: int
    reason: str
    approved_by: str
    created_at: datetime