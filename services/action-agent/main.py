import os

import httpx
import uvicorn
from google.adk.a2a.utils.agent_to_a2a import to_a2a
from google.adk.agents import LlmAgent
from starlette.responses import JSONResponse

from contracts.action import ActionProposal
from policy.rules import OrderSnapshot, evaluate_refund_policy

STORE_URL = os.getenv("STORE_URL", "http://127.0.0.1:8001")
LLM_MODEL = os.getenv("LLM_MODEL", "gemini-3.5-flash-lite")
A2A_HOST = os.getenv("A2A_PUBLIC_HOST", "localhost")
A2A_PORT = int(os.getenv("PORT", "8003"))


async def check_refund_policy(
    order_id: str,
    requested_amount_cents: int | None = None,
) -> dict:
    """Fetch order state from store_api (read-only) and evaluate deterministic refund policy."""
    async with httpx.AsyncClient(timeout=5.0) as client:
        res = await client.get(f"{STORE_URL}/orders/{order_id}")
    if res.status_code == 404:
        return {
            "found": False,
            "decision": "deny",
            "rule_id": "ORDER_NOT_FOUND",
            "requires_approval": False,
            "reason": f"Order {order_id} was not found.",
        }
    res.raise_for_status()
    order = OrderSnapshot.model_validate(res.json())
    amount = requested_amount_cents if requested_amount_cents is not None else order.amount_cents
    decision = evaluate_refund_policy(order, amount)
    return {
        "found": True,
        "order_id": order.order_id,
        "order_amount_cents": order.amount_cents,
        "requested_amount_cents": amount,
        "decision": decision.decision,
        "rule_id": decision.rule_id,
        "requires_approval": decision.requires_approval,
        "reason": decision.reason,
    }


root_agent = LlmAgent(
    name="propose_action",
    model=LLM_MODEL,
    description="Proposes store support actions checked against deterministic policy rules.",
    instruction=(
        "You evaluate customer refund or order requests and return a structured ActionProposal. "
        "Whenever an order_id is mentioned (e.g. ORD-5001), call check_refund_policy first. "
        "Map decision='allow' to action_type='refund', risk_level='low', requires_approval=False; "
        "decision='require_approval' to action_type='refund', risk_level='high', requires_approval=True; "
        "decision='deny' to action_type='deny_refund', risk_level='medium', requires_approval=False. "
        "Copy the exact rule_id into policy_citation. "
        "If no order_id is provided, set action_type='escalate', policy_citation='MISSING_ORDER_ID', "
        "risk_level='medium', requires_approval=False."
    ),
    tools=[check_refund_policy],
    output_schema=ActionProposal,
)

a2a_app = to_a2a(root_agent, host=A2A_HOST, port=A2A_PORT)


async def health(request):
    return JSONResponse({"status": "ok"})


a2a_app.add_route("/health", health, methods=["GET"])


if __name__ == "__main__":
    uvicorn.run(a2a_app, host="127.0.0.1", port=A2A_PORT)