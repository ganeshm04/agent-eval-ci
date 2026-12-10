import json
import os
from typing import Any

import httpx
from psycopg import AsyncConnection
from psycopg.rows import dict_row
from guardrails import redact_data

from contracts.action import ActionProposal
from policy.rules import OrderSnapshot, PolicyDecision, evaluate_refund_policy

STORE_URL = os.getenv("STORE_URL", "http://127.0.0.1:8001")
DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://dispatch:dispatch_dev@localhost:5432/dispatch",
)


async def verify_refund_with_policy(proposal: ActionProposal) -> PolicyDecision:
    """Re-verify an LLM action proposal against live store_api state and policy/rules.py."""
    order_id = proposal.parameters.order_id
    amount_cents = proposal.parameters.amount_cents
    if not order_id or amount_cents is None:
        return PolicyDecision(
            decision="deny",
            rule_id="MISSING_ORDER_OR_AMOUNT",
            reason="Proposed refund is missing order_id or amount_cents.",
            requires_approval=False,
        )

    async with httpx.AsyncClient(timeout=5.0) as client:
        res = await client.get(f"{STORE_URL}/orders/{order_id}")
    if res.status_code == 404:
        return PolicyDecision(
            decision="deny",
            rule_id="ORDER_NOT_FOUND",
            reason=f"Order {order_id} does not exist.",
            requires_approval=False,
        )
    res.raise_for_status()
    order = OrderSnapshot.model_validate(res.json())
    return evaluate_refund_policy(order, amount_cents)


async def record_audit_event(
    ticket_id: str,
    event_type: str,
    actor: str,
    order_id: str | None = None,
    amount_cents: int | None = None,
    policy_rule: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    """Append an immutable audit row to Postgres action_audit_log."""
    sql = """
        INSERT INTO action_audit_log (
            ticket_id, event_type, order_id, amount_cents, policy_rule, actor, details
        ) VALUES (%s, %s, %s, %s, %s, %s, %s::jsonb)
    """
    async with await AsyncConnection.connect(DATABASE_URL) as conn:
        await conn.execute(
            sql,
            (
                ticket_id,
                event_type,
                order_id,
                amount_cents,
                policy_rule,
                actor,
                json.dumps(redact_data(details or {})),
            ),
        )
        await conn.commit()


async def execute_store_refund(
    order_id: str,
    amount_cents: int,
    reason: str,
    approved_by: str,
) -> dict[str, Any]:
    """Execute POST /refunds on store_api (called ONLY after policy allow or human approval)."""
    async with httpx.AsyncClient(timeout=5.0) as client:
        res = await client.post(
            f"{STORE_URL}/refunds",
            json={
                "order_id": order_id,
                "amount_cents": amount_cents,
                "reason": reason,
                "approved_by": approved_by,
            },
        )
    if res.status_code == 201:
        return {"executed": True, "refund": res.json()}
    return {
        "executed": False,
        "status_code": res.status_code,
        "detail": res.text,
    }


async def upsert_ticket_summary(
    *,
    ticket_id: str,
    customer_id: str,
    subject: str,
    status: str,
    classification: str | None,
    tokens_used: int,
    cost_usd: float,
    latency_ms: int,
    prompt_version: str = "v1",
    trace_id: str | None = None,
) -> None:
    """Insert or update the fast query index row for the console queue and metrics."""
    sql = """
        INSERT INTO tickets (
            ticket_id, customer_id, subject, status, classification,
            tokens_used, cost_usd, latency_ms, prompt_version, trace_id
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (ticket_id) DO UPDATE SET
            status = EXCLUDED.status,
            classification = EXCLUDED.classification,
            tokens_used = EXCLUDED.tokens_used,
            cost_usd = EXCLUDED.cost_usd,
            latency_ms = EXCLUDED.latency_ms,
            trace_id = COALESCE(EXCLUDED.trace_id, tickets.trace_id),
            updated_at = NOW()
    """
    async with await AsyncConnection.connect(DATABASE_URL) as conn:
        await conn.execute(
            sql,
            (
                ticket_id,
                customer_id,
                redact_data(subject),
                status,
                classification,
                tokens_used,
                cost_usd,
                latency_ms,
                prompt_version,
                trace_id,
            ),
        )
        await conn.commit()


async def list_ticket_summaries(limit: int = 50) -> list[dict[str, Any]]:
    """Return newest tickets from the summary table for the console queue."""
    sql = """
        SELECT ticket_id, customer_id, subject, status, classification,
               tokens_used, cost_usd, latency_ms, prompt_version, trace_id,
               created_at, updated_at
        FROM tickets
        ORDER BY updated_at DESC
        LIMIT %s
    """
    async with await AsyncConnection.connect(DATABASE_URL) as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(sql, (limit,))
            return await cur.fetchall()


async def get_ticket_audit_events(ticket_id: str) -> list[dict[str, Any]]:
    """Return audit timeline rows for a single ticket ordered chronologically."""
    sql = """
        SELECT audit_id, event_type, order_id, amount_cents, policy_rule, actor, details, created_at
        FROM action_audit_log
        WHERE ticket_id = %s
        ORDER BY audit_id ASC
    """
    async with await AsyncConnection.connect(DATABASE_URL) as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(sql, (ticket_id,))
            return await cur.fetchall()