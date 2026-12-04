import os
from collections.abc import Iterator

import httpx
import psycopg
import pytest
from pydantic import ValidationError

from contracts.ticket import Ticket

STORE_URL = os.getenv("STORE_URL", "http://127.0.0.1:8001")
HOST_DB_URL = os.getenv(
    "HOST_DB_URL",
    "postgresql://dispatch:dispatch_dev@localhost:5432/dispatch",
)


@pytest.fixture
def clean_ord_5002() -> Iterator[None]:
    def _delete() -> None:
        with psycopg.connect(HOST_DB_URL) as conn:
            conn.execute("DELETE FROM refunds WHERE order_id = %s", ("ORD-5002",))

    _delete()
    yield
    _delete()


def test_ticket_defaults_and_validation() -> None:
    ticket = Ticket(
        ticket_id="TKT-1",
        customer_id="CUST-1001",
        subject="Broken hub",
        body="My USB-C hub stopped working after two days.",
    )
    assert ticket.status == "open"
    assert ticket.prompt_version == "v1"
    assert ticket.order_id is None
    assert ticket.created_at.tzinfo is not None

    with pytest.raises(ValidationError):
        Ticket(
            ticket_id="TKT-2",
            customer_id="CUST-1001",
            subject="hi",
            body="Too short subject.",
        )


def test_store_health_and_seeded_orders() -> None:
    health = httpx.get(f"{STORE_URL}/health", timeout=5.0)
    assert health.status_code == 200
    assert health.json() == {"status": "ok"}

    order = httpx.get(f"{STORE_URL}/orders/ORD-5001", timeout=5.0)
    assert order.status_code == 200
    body = order.json()
    assert body["amount_cents"] == 2499
    assert body["customer_tier"] == "standard"
    assert body["refunded"] is False

    missing = httpx.get(f"{STORE_URL}/orders/ORD-9999", timeout=5.0)
    assert missing.status_code == 404


def test_refund_lifecycle_and_duplicate_block(clean_ord_5002: None) -> None:
    payload = {
        "order_id": "ORD-5002",
        "amount_cents": 24900,
        "reason": "Right ear cup dead on arrival",
        "approved_by": "human:supervisor1",
    }
    first = httpx.post(f"{STORE_URL}/refunds", json=payload, timeout=5.0)
    assert first.status_code == 201
    assert first.json()["order_id"] == "ORD-5002"

    second = httpx.post(f"{STORE_URL}/refunds", json=payload, timeout=5.0)
    assert second.status_code == 409

    updated_order = httpx.get(f"{STORE_URL}/orders/ORD-5002", timeout=5.0)
    assert updated_order.json()["refunded"] is True


def test_refund_missing_order_returns_404() -> None:
    payload = {
        "order_id": "ORD-MISSING",
        "amount_cents": 1000,
        "reason": "Missing order test",
        "approved_by": "auto_policy",
    }
    res = httpx.post(f"{STORE_URL}/refunds", json=payload, timeout=5.0)
    assert res.status_code == 404