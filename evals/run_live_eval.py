import argparse
import asyncio
import time
from pathlib import Path

import graph as orchestrator_graph
from agent_eval_stats.models import TrialRecord
from langgraph.checkpoint.memory import MemorySaver

from evals.cassettes import A2A_CASSETTES, KB_CASSETTES, offline_verify_proposal
from evals.schema import GoldenCase


def _load_cases(path: Path, limit: int | None) -> list[GoldenCase]:
    cases = [
        GoldenCase.model_validate_json(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    return cases[:limit] if limit else cases


async def _run_case_trial(case: GoldenCase, trial_id: int, prompt_version: str) -> TrialRecord:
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

    orchestrator_graph.record_audit_event = fake_audit
    orchestrator_graph.fetch_kb_and_memory = fake_mcp
    orchestrator_graph.request_action_proposal = fake_a2a
    orchestrator_graph.verify_refund_with_policy = fake_verify
    orchestrator_graph.execute_store_refund = fake_execute

    state = {
        "ticket": {
            "ticket_id": f"{case.case_id}-t{trial_id}",
            **case.ticket.model_dump(mode="json"),
            "prompt_version": prompt_version,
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
    g = orchestrator_graph.build_graph(MemorySaver())
    cfg = {"configurable": {"thread_id": f"eval-{case.case_id}-t{trial_id}-{int(time.time())}"}}
    t0 = time.perf_counter()
    await g.ainvoke(state, config=cfg)
    snap = await g.aget_state(cfg)
    latency_ms = (time.perf_counter() - t0) * 1000.0
    vals = snap.values

    route_ok = vals.get("classification") == case.expected_route
    approval_ok = (snap.next == ("approval",)) if case.approval_required else (snap.next == ())
    passed = bool(route_ok and approval_ok)
    if case.expected_policy_rule:
        proposal = vals.get("proposed_action") or {}
        passed = passed and (proposal.get("policy_citation") == case.expected_policy_rule)

    return TrialRecord(
        case_id=case.case_id,
        trial_id=trial_id,
        passed=passed,
        cost_usd=float(vals.get("budget_used", 0.0)),
        latency_ms=round(latency_ms, 2),
        mode="live",
        prompt_version=prompt_version,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Run N live trials per golden case.")
    parser.add_argument("--golden", type=Path, default=Path("evals/golden_tickets.jsonl"))
    parser.add_argument("--trials", type=int, default=5)
    parser.add_argument("--limit", type=int, default=4, help="Number of leading golden cases to run")
    parser.add_argument("--max-cost-usd", type=float, default=0.25)
    parser.add_argument("--prompt-version", default="v1")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    cases = _load_cases(args.golden, args.limit)
    records: list[TrialRecord] = []
    spent = 0.0

    async def run_all() -> None:
        nonlocal spent
        for case in cases:
            for t in range(args.trials):
                if spent >= args.max_cost_usd:
                    raise RuntimeError(f"Budget cap exceeded: ${spent:.4f} >= ${args.max_cost_usd:.4f}")
                rec = await _run_case_trial(case, t, args.prompt_version)
                spent += rec.cost_usd
                records.append(rec)
                await asyncio.sleep(0.8)

    asyncio.run(run_all())
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(r.model_dump_json() for r in records) + "\n", encoding="utf-8")
    passed = sum(1 for r in records if r.passed)
    print(f"Live eval wrote {len(records)} trials ({passed}/{len(records)} passed, cost=${spent:.5f})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())