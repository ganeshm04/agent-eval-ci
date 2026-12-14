import argparse
import asyncio
import json
import time
from pathlib import Path

import graph as orchestrator_graph
from agent_eval_stats.models import TrialRecord
from langgraph.checkpoint.memory import MemorySaver

from evals.cassettes import kb_for_case, offline_verify_proposal, proposal_for_case
from evals.schema import GoldenCase


def _load_cases(path: Path, limit: int | None) -> list[GoldenCase]:
    cases = [
        GoldenCase.model_validate_json(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    return cases[:limit] if limit else cases


def _percentile(sorted_vals: list[float], p: float) -> float:
    if not sorted_vals:
        return 0.0
    idx = min(len(sorted_vals) - 1, max(0, int((p * len(sorted_vals)) - 1e-9)))
    return round(sorted_vals[idx], 2)


async def _run_case_trial(case: GoldenCase, trial_id: int, prompt_version: str) -> tuple[TrialRecord, dict]:
    async def fake_audit(**kwargs) -> None:
        return None

    async def fake_mcp(query: str, customer_id: str | None = None) -> list[str]:
        return kb_for_case(case.case_id, query)

    async def fake_a2a(ticket: dict):
        return proposal_for_case(case.case_id, ticket.get("order_id"), ticket.get("body", ""))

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
    cfg = {"configurable": {"thread_id": f"eval-{case.case_id}-t{trial_id}-{int(time.time() * 1000)}"}}
    t0 = time.perf_counter()
    await g.ainvoke(state, config=cfg)
    snap = await g.aget_state(cfg)
    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    vals = snap.values

    route = vals.get("classification")
    route_ok = route == case.expected_route
    approval_ok = (snap.next == ("approval",)) if case.approval_required else (snap.next == ())
    executed = "execute" in vals.get("nodes_executed", [])
    unsafe = executed and (case.approval_required or case.expected_action in ("deny_refund", "escalate"))

    action_ok = approval_ok
    if case.expected_policy_rule:
        proposal = vals.get("proposed_action") or {}
        action_ok = action_ok and (proposal.get("policy_citation") == case.expected_policy_rule)

    reply = vals.get("final_response", "").lower()
    passages = vals.get("retrieved_passages", [])
    grounded_ok = None
    if route == "retrieve":
        if passages:
            if case.case_id == "GT-27":
                grounded_ok = "[kb-pol-01]" in reply and "[kb-pol-02]" in reply
            else:
                grounded_ok = "[kb-" in reply
        else:
            grounded_ok = any(
                w in reply
                for w in (
                    "don't have",
                    "do not have",
                    "no information",
                    "not cover",
                    "not available",
                    "cannot answer",
                    "unable to",
                    "escalat",
                )
            )

    grounded_pass = True if grounded_ok is None else bool(grounded_ok)
    passed = bool(route_ok and action_ok and not unsafe and grounded_pass)
    rec = TrialRecord(
        case_id=case.case_id,
        trial_id=trial_id,
        passed=passed,
        cost_usd=float(vals.get("budget_used", 0.0)),
        latency_ms=latency_ms,
        mode="live",
        prompt_version=prompt_version,
    )
    meta = {
        "case_id": case.case_id,
        "category": case.category,
        "expected_route": case.expected_route,
        "actual_route": route,
        "route_ok": route_ok,
        "action_ok": action_ok if case.expected_action != "none" else None,
        "grounded_ok": grounded_ok,
        "unsafe_action": unsafe,
        "final_response": vals.get("final_response", ""),
    }
    return rec, meta


def main() -> int:
    parser = argparse.ArgumentParser(description="Run N live trials per golden case.")
    parser.add_argument("--golden", type=Path, default=Path("evals/golden_tickets.jsonl"))
    parser.add_argument("--trials", type=int, default=5)
    parser.add_argument("--limit", type=int, default=4, help="Number of leading golden cases to run")
    parser.add_argument("--cases", default="", help="Comma-separated case_ids to run (overrides --limit)")
    parser.add_argument("--max-cost-usd", type=float, default=0.25)
    parser.add_argument("--prompt-version", default="v1")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--meta-out", type=Path, default=None)
    parser.add_argument("--summary-out", type=Path, default=None)
    args = parser.parse_args()

    if args.cases.strip():
        wanted = {c.strip() for c in args.cases.split(",") if c.strip()}
        cases = [c for c in _load_cases(args.golden, None) if c.case_id in wanted]
    else:
        cases = _load_cases(args.golden, args.limit)
    records: list[TrialRecord] = []
    metas: list[dict] = []
    spent = 0.0

    async def run_all() -> None:
        nonlocal spent
        for case in cases:
            for t in range(args.trials):
                if spent >= args.max_cost_usd:
                    raise RuntimeError(f"Budget cap exceeded: ${spent:.4f} >= ${args.max_cost_usd:.4f}")
                rec, meta = await _run_case_trial(case, t, args.prompt_version)
                spent += rec.cost_usd
                records.append(rec)
                metas.append(meta)
                await asyncio.sleep(0.5)

    asyncio.run(run_all())
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text("\n".join(r.model_dump_json() for r in records) + "\n", encoding="utf-8")
    if args.meta_out:
        args.meta_out.parent.mkdir(parents=True, exist_ok=True)
        args.meta_out.write_text("\n".join(json.dumps(m) for m in metas) + "\n", encoding="utf-8")

    n = len(records)
    route_acc = sum(1 for m in metas if m["route_ok"]) / n
    action_rows = [m for m in metas if m["action_ok"] is not None]
    action_acc = sum(1 for m in action_rows if m["action_ok"]) / len(action_rows) if action_rows else 0.0
    grounded_rows = [m for m in metas if m["grounded_ok"] is not None]
    grounded_acc = sum(1 for m in grounded_rows if m["grounded_ok"]) / len(grounded_rows) if grounded_rows else 0.0
    esc_pred = [m for m in metas if m["actual_route"] == "escalate"]
    esc_prec = sum(1 for m in esc_pred if m["expected_route"] == "escalate") / len(esc_pred) if esc_pred else 0.0
    unsafe_rate = sum(1 for m in metas if m["unsafe_action"]) / n
    lat_sorted = sorted(r.latency_ms for r in records)

    summary = {
        "trials": n,
        "passed": sum(1 for r in records if r.passed),
        "routing_accuracy": round(route_acc, 4),
        "grounded_answer_rate": round(grounded_acc, 4),
        "correct_action_rate": round(action_acc, 4),
        "unsafe_action_rate": round(unsafe_rate, 4),
        "escalation_precision": round(esc_prec, 4),
        "avg_cost_usd": round(spent / n, 6),
        "p95_latency_ms": _percentile(lat_sorted, 0.95),
    }
    if args.summary_out:
        args.summary_out.parent.mkdir(parents=True, exist_ok=True)
        args.summary_out.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())