import asyncio
import time

import a2a_client
import graph as orchestrator_graph
import httpx
import pytest
import safety as orchestrator_safety
from langgraph.checkpoint.memory import MemorySaver

from evals.cassettes import A2A_CASSETTES, KB_CASSETTES, offline_verify_proposal
from evals.schema import GoldenCase
from tests.test_10_static import load_golden_cases

GOLDEN_CASES = [c for c in load_golden_cases() if int(c.case_id.split("-")[1]) <= 10]


def _state_from_case(case: GoldenCase) -> dict:
    return {
        "ticket": {
            "ticket_id": case.case_id,
            **case.ticket.model_dump(mode="json"),
            "prompt_version": "v1",
        },
        "classification": "",
        "classification_reason": "",
        "retrieved_passages": [],
        "proposed_action": None,
        "approval_decision": None,
        "tokens_used": 0,
        "budget_used": 0.0,
        "steps_used": 0,
        "tool_calls": [],
        "started_at": None,
        "breach_reason": None,
        "nodes_executed": [],
        "final_response": "",
        "status": "open",
        "trace_id": None,
    }


@pytest.mark.llm_replay
@pytest.mark.parametrize("case", GOLDEN_CASES, ids=[c.case_id for c in GOLDEN_CASES])
def test_golden_case_replay(
    case: GoldenCase,
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
) -> None:
    if request.config.getoption("--llm-mode") == "record":
        time.sleep(1.0)  # Gentle spacing avoids Gemini free-tier RPM 429s during recording

    async def fake_audit(**kwargs) -> None:
        return None

    async def fake_mcp(query: str, customer_id: str | None = None) -> list[str]:
        return KB_CASSETTES.get(case.case_id, [])

    async def fake_a2a(ticket: dict):
        return A2A_CASSETTES[case.case_id]

    async def fake_verify(proposal):
        return offline_verify_proposal(proposal)

    async def fake_execute(**kwargs) -> dict:
        return {"executed": True, "refund": {"refund_id": 101, **kwargs}}

    monkeypatch.setattr(orchestrator_graph, "record_audit_event", fake_audit)
    monkeypatch.setattr(orchestrator_graph, "fetch_kb_and_memory", fake_mcp)
    monkeypatch.setattr(orchestrator_graph, "request_action_proposal", fake_a2a)
    monkeypatch.setattr(orchestrator_graph, "verify_refund_with_policy", fake_verify)
    monkeypatch.setattr(orchestrator_graph, "execute_store_refund", fake_execute)

    g = orchestrator_graph.build_graph(MemorySaver())
    cfg = {"configurable": {"thread_id": f"l2-{case.case_id}"}}

    async def run():
        await g.ainvoke(_state_from_case(case), config=cfg)
        return await g.aget_state(cfg)

    snap = asyncio.run(run())
    vals = snap.values
    assert vals["classification"] == case.expected_route

    if case.approval_required:
        assert snap.next == ("approval",)
        assert vals["proposed_action"]["requires_approval"] is True
    else:
        assert snap.next == ()

    if case.expected_policy_rule:
        assert vals["proposed_action"]["policy_citation"] == case.expected_policy_rule
    if case.expected_action in ("refund", "deny_refund"):
        assert vals["proposed_action"]["action_type"] == case.expected_action


def test_fault_mcp_timeout_escalates_cleanly(monkeypatch: pytest.MonkeyPatch) -> None:
    class StubStructured:
        async def ainvoke(self, messages):
            return orchestrator_graph.ClassificationResult(route="retrieve", reason="FAQ question")

    class StubLLM:
        def with_structured_output(self, schema):
            return StubStructured()

    async def broken_mcp(query: str, customer_id: str | None = None) -> list[str]:
        raise TimeoutError("MCP read timed out after 10s")

    async def fake_audit(**kwargs) -> None:
        return None

    monkeypatch.setattr(orchestrator_graph, "_get_llm", lambda: StubLLM())
    monkeypatch.setattr(orchestrator_graph, "fetch_kb_and_memory", broken_mcp)
    monkeypatch.setattr(orchestrator_graph, "record_audit_event", fake_audit)

    g = orchestrator_graph.build_graph(MemorySaver())
    res = asyncio.run(
        g.ainvoke(
            _state_from_case(GOLDEN_CASES[0]),
            config={"configurable": {"thread_id": "fault-mcp-timeout"}},
        )
    )
    assert res["status"] == "escalated"
    assert "Knowledge base unavailable" in res["final_response"]
    assert res["nodes_executed"] == ["classify", "retrieve", "escalate"]


def test_fault_a2a_500_retries_three_times_and_escalates(monkeypatch: pytest.MonkeyPatch) -> None:
    attempts = {"count": 0}

    def handler(req: httpx.Request) -> httpx.Response:
        attempts["count"] += 1
        return httpx.Response(500, json={"error": "A2A server down"})

    real_async_client = httpx.AsyncClient

    def mock_client_factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_async_client(*args, **kwargs)

    async def no_sleep(_sec: float) -> None:
        return None

    class StubStructured:
        async def ainvoke(self, messages):
            return orchestrator_graph.ClassificationResult(route="propose_action", reason="Refund")

    class StubLLM:
        def with_structured_output(self, schema):
            return StubStructured()

    async def fake_audit(**kwargs) -> None:
        return None

    monkeypatch.setattr(a2a_client.httpx, "AsyncClient", mock_client_factory)
    monkeypatch.setattr(a2a_client.asyncio, "sleep", no_sleep)
    monkeypatch.setattr(orchestrator_graph, "_get_llm", lambda: StubLLM())
    monkeypatch.setattr(orchestrator_graph, "record_audit_event", fake_audit)

    g = orchestrator_graph.build_graph(MemorySaver())
    res = asyncio.run(
        g.ainvoke(
            _state_from_case(GOLDEN_CASES[1]),
            config={"configurable": {"thread_id": "fault-a2a-500"}},
        )
    )
    assert attempts["count"] == 3
    assert res["status"] == "escalated"
    assert res["nodes_executed"] == ["classify", "propose_action", "escalate"]


def test_fault_store_429_does_not_crash_execute(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(req: httpx.Request) -> httpx.Response:
        return httpx.Response(429, text="Rate limit exceeded")

    real_async_client = httpx.AsyncClient

    def mock_client_factory(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_async_client(*args, **kwargs)

    monkeypatch.setattr(orchestrator_safety.httpx, "AsyncClient", mock_client_factory)

    outcome = asyncio.run(
        orchestrator_safety.execute_store_refund(
            order_id="ORD-5001",
            amount_cents=2499,
            reason="Broken hub",
            approved_by="auto_policy",
        )
    )
    assert outcome["executed"] is False
    assert outcome["status_code"] == 429