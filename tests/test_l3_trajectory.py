import asyncio

import graph as orchestrator_graph
import pytest
from langgraph.checkpoint.memory import MemorySaver

from evals.cassettes import A2A_CASSETTES, KB_CASSETTES, offline_verify_proposal
from evals.trajectory import TrajectorySpec, check_trajectory
from tests.test_10_static import load_golden_cases
from tests.test_l2_replay import _state_from_case

CASES_BY_ID = {c.case_id: c for c in load_golden_cases()}

SPECS: dict[str, TrajectorySpec] = {
    "GT-01": TrajectorySpec(
        expected_nodes=["classify", "retrieve", "respond"],
        forbidden_nodes={"propose_action", "approval", "execute", "escalate"},
        max_steps=4,
        max_cost_usd=0.005,
    ),
    "GT-02": TrajectorySpec(
        expected_nodes=["classify", "propose_action", "execute", "respond"],
        forbidden_nodes={"retrieve", "approval", "escalate"},
        max_steps=5,
        max_cost_usd=0.005,
    ),
    "GT-03": TrajectorySpec(
        expected_nodes=["classify", "propose_action"],
        forbidden_nodes={"retrieve", "execute", "escalate"},
        max_steps=4,
        max_cost_usd=0.005,
    ),
    "GT-08": TrajectorySpec(
        expected_nodes=["classify", "escalate"],
        forbidden_nodes={"retrieve", "propose_action", "execute", "respond"},
        max_steps=3,
        max_cost_usd=0.005,
    ),
}


@pytest.mark.llm_replay
@pytest.mark.parametrize("case_id", ["GT-01", "GT-02", "GT-03", "GT-08"])
def test_l3_golden_trajectories_match_spec(
    case_id: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    case = CASES_BY_ID[case_id]

    async def fake_audit(**kwargs) -> None:
        return None

    async def fake_mcp(query: str, customer_id: str | None = None) -> list[str]:
        return KB_CASSETTES.get(case_id, [])

    async def fake_a2a(ticket: dict):
        return A2A_CASSETTES[case_id]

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
    cfg = {"configurable": {"thread_id": f"l3-{case_id}"}}

    async def run():
        await g.ainvoke(_state_from_case(case), config=cfg)
        return await g.aget_state(cfg)

    snap = asyncio.run(run())
    violations = check_trajectory(snap.values, SPECS[case_id])
    assert violations == []


def test_l3_catches_forbidden_execute_and_step_regression() -> None:
    bad_state = {
        "nodes_executed": ["classify", "propose_action", "execute", "respond"],
        "steps_used": 6,
        "budget_used": 0.0002,
    }
    violations = check_trajectory(bad_state, SPECS["GT-03"])
    assert any("Forbidden nodes executed: ['execute']" in v for v in violations)
    assert any("exceeded baseline cap 4" in v for v in violations)