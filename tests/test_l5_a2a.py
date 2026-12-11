import asyncio

import httpx
import main as action_main
from starlette.testclient import TestClient


def test_l5_a2a_agent_card_and_health() -> None:
    with TestClient(action_main.a2a_app) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json() == {"status": "ok"}

        card_res = client.get("/.well-known/agent-card.json")
        assert card_res.status_code == 200
        card = card_res.json()
        assert card["name"] == "propose_action"
        assert card.get("description")
        assert card.get("supportedInterfaces")
        assert card.get("skills")


def test_l5_a2a_rejects_unknown_jsonrpc_method_cleanly() -> None:
    with TestClient(action_main.a2a_app) as client:
        res = client.post(
            "/",
            json={
                "jsonrpc": "2.0",
                "id": "l5-1",
                "method": "nonexistent/method",
                "params": {},
            },
        )
        assert res.status_code == 200
        body = res.json()
        assert body["jsonrpc"] == "2.0"
        assert body["id"] == "l5-1"
        assert "error" in body


def test_l5_action_tool_checks_policy_with_mocked_store(monkeypatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "order_id": "ORD-5002",
                "customer_id": "CUST-1002",
                "customer_tier": "vip",
                "amount_cents": 24900,
                "status": "delivered",
                "delivered_at": "2026-12-01T12:00:00Z",
                "refunded": False,
            },
        )

    orig_client = httpx.AsyncClient

    def mock_client(*args, **kwargs):
        return orig_client(transport=httpx.MockTransport(handler))

    monkeypatch.setattr(action_main.httpx, "AsyncClient", mock_client)
    res = asyncio.run(action_main.check_refund_policy("ORD-5002"))
    assert res["decision"] == "require_approval"
    assert res["rule_id"] == "R5_AUTO_REFUND_LIMIT"
    assert res["requires_approval"] is True