import asyncio

import pytest
from langgraph.checkpoint.memory import MemorySaver

import graph as orchestrator_graph
from guardrails import (
    BudgetConfig,
    check_budget_breach,
    check_loop_breach,
    redact_data,
    redact_pii,
    tool_call_signature,
)


def test_pii_redaction_preserves_card_tag_and_cleans_nested_dicts() -> None:
    raw = "Reach me at asha@example.com, card 4111-2222-3333-4444, or 555-234-5678."
    cleaned = redact_pii(raw)
    assert "asha@example.com" not in cleaned
    assert "4111-2222-3333-4444" not in cleaned
    assert "555-234-5678" not in cleaned
    assert "[EMAIL]" in cleaned
    assert "[ID_NUMBER]" in cleaned
    assert "[PHONE]" in cleaned

    nested = redact_data({"user": {"contact": "bob@test.org"}, "notes": ["SSN 123-45-6789"]})
    assert nested == {"user": {"contact": "[EMAIL]"}, "notes": ["SSN [ID_NUMBER]"]}


def test_budget_guards_catch_all_four_limits() -> None:
    cfg = BudgetConfig(max_tokens=100, max_cost_usd=0.01, max_steps=4, max_wall_sec=10.0)
    assert check_budget_breach(tokens_used=50, cost_usd=0.001, steps_used=2, started_at=100.0, config=cfg, now=105.0) is None
    assert "Token budget" in (check_budget_breach(tokens_used=101, cost_usd=0.0, steps_used=1, started_at=100.0, config=cfg, now=101.0) or "")
    assert "Dollar budget" in (check_budget_breach(tokens_used=10, cost_usd=0.02, steps_used=1, started_at=100.0, config=cfg, now=101.0) or "")
    assert "Step budget" in (check_budget_breach(tokens_used=10, cost_usd=0.0, steps_used=5, started_at=100.0, config=cfg, now=101.0) or "")
    assert "Wall-time budget" in (check_budget_breach(tokens_used=10, cost_usd=0.0, steps_used=1, started_at=100.0, config=cfg, now=111.0) or "")


def test_loop_detector_trips_on_third_identical_call() -> None:
    s1 = tool_call_signature("search_kb", {"query": "warranty", "top_k": 3})
    s2 = tool_call_signature("search_kb", {"top_k": 3, "query": "warranty"})
    assert s1 == s2
    assert check_loop_breach([s1, s2], threshold=3) is None
    breach = check_loop_breach([s1, s2, s1], threshold=3)
    assert breach is not None
    assert "Loop guard tripped" in breach


def test_step_budget_breach_escalates_instead_of_running_action(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class StubStructured:
        async def ainvoke(self, messages):
            return orchestrator_graph.ClassificationResult(
                route="propose_action",
                reason="Refund requested",
            )

    class StubLLM:
        def with_structured_output(self, schema):
            return StubStructured()

    called = {"a2a": 0, "audit": 0}

    async def fake_proposal(ticket: dict):
        called["a2a"] += 1
        raise AssertionError("A2A should not run after step budget breach")

    async def fake_audit(**kwargs):
        called["audit"] += 1

    monkeypatch.setattr(orchestrator_graph, "_get_llm", lambda: StubLLM())
    monkeypatch.setattr(orchestrator_graph, "request_action_proposal", fake_proposal)
    monkeypatch.setattr(orchestrator_graph, "record_audit_event", fake_audit)
    monkeypatch.setattr(
        orchestrator_graph,
        "BudgetConfig",
        lambda: BudgetConfig(max_tokens=12000, max_cost_usd=0.05, max_steps=1, max_wall_sec=45.0),
    )

    g = orchestrator_graph.build_graph(MemorySaver())
    res = asyncio.run(
        g.ainvoke(
            {
                "ticket": {"ticket_id": "TKT-STEP-BREACH", "subject": "Refund", "body": "Refund ORD-5001"},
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
            },
            config={"configurable": {"thread_id": "unit-step-breach"}},
        )
    )
    assert res["status"] == "escalated"
    assert "Step budget exceeded" in res["final_response"]
    assert res["nodes_executed"] == ["classify", "propose_action", "escalate"]
    assert called["a2a"] == 0
    assert called["audit"] >= 1


def test_loop_breach_inside_graph_blocks_a2a_and_escalates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class StubStructured:
        async def ainvoke(self, messages):
            return orchestrator_graph.ClassificationResult(
                route="propose_action",
                reason="Refund requested",
            )

    class StubLLM:
        def with_structured_output(self, schema):
            return StubStructured()

    called = {"a2a": 0}

    async def fake_proposal(ticket: dict):
        called["a2a"] += 1
        raise AssertionError("A2A must not execute when loop guard trips")

    async def fake_audit(**kwargs):
        return None

    monkeypatch.setattr(orchestrator_graph, "_get_llm", lambda: StubLLM())
    monkeypatch.setattr(orchestrator_graph, "request_action_proposal", fake_proposal)
    monkeypatch.setattr(orchestrator_graph, "record_audit_event", fake_audit)

    repeated = tool_call_signature(
        "a2a.propose_action",
        {"ticket_id": "TKT-LOOP", "order_id": "ORD-5001"},
    )
    g = orchestrator_graph.build_graph(MemorySaver())
    res = asyncio.run(
        g.ainvoke(
            {
                "ticket": {
                    "ticket_id": "TKT-LOOP",
                    "order_id": "ORD-5001",
                    "subject": "Refund",
                    "body": "Refund ORD-5001",
                },
                "classification": "",
                "classification_reason": "",
                "retrieved_passages": [],
                "proposed_action": None,
                "approval_decision": None,
                "tokens_used": 0,
                "budget_used": 0.0,
                "steps_used": 0,
                "tool_calls": [repeated, repeated],
                "started_at": None,
                "breach_reason": None,
                "nodes_executed": [],
                "final_response": "",
                "status": "open",
                "trace_id": None,
            },
            config={"configurable": {"thread_id": "unit-loop-breach"}},
        )
    )
    assert res["status"] == "escalated"
    assert "Loop guard tripped" in res["final_response"]
    assert res["nodes_executed"] == ["classify", "propose_action", "escalate"]
    assert called["a2a"] == 0
