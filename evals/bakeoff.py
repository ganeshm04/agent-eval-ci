import json
import os
import subprocess
import sys
from pathlib import Path

from agent_eval_stats.cli import load_trials_jsonl
from agent_eval_stats.core import (
    bootstrap_median_diff,
    pass_rate_regressed,
    stratified_bootstrap_median_diff,
)

PREREG_PATH = Path("evals/bakeoff_prereg.json")
OUT_PATH = Path("evals/results/bakeoff_summary.json")
BASE_CORE = Path("evals/results/bakeoff_base_core.jsonl")
BASE_RET = Path("evals/results/bakeoff_base_retrieval.jsonl")
BASE_ADV = Path("evals/results/bakeoff_base_adv.jsonl")


def _run_cmd(cmd: list[str], *, mutation: str = "", extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["PYTHONPATH"] = f".{os.pathsep}services{os.sep}orchestrator"
    if mutation:
        env["DISPATCH_BAKEOFF_MUTATION"] = mutation
    else:
        env.pop("DISPATCH_BAKEOFF_MUTATION", None)
    if extra_env:
        env.update(extra_env)
    return subprocess.run(cmd, env=env, capture_output=True, text=True, check=False)


def _run_live(cases: str, out_path: Path, *, mutation: str = "", trials: int = 5) -> list:
    res = _run_cmd(
        [
            sys.executable,
            "evals/run_live_eval.py",
            "--cases",
            cases,
            "--trials",
            str(trials),
            "--out",
            str(out_path),
        ],
        mutation=mutation,
        extra_env={"LLM_PROVIDER": "deepseek"},
    )
    if res.returncode != 0:
        raise RuntimeError(f"Live eval failed ({mutation or 'baseline'}):\n{res.stdout}\n{res.stderr}")
    return load_trials_jsonl(out_path)


def _replay_hash_changed(test_target: str, keyword: str, *, mutation: str) -> tuple[bool, int, str]:
    res = _run_cmd(
        [sys.executable, "-m", "pytest", "-v", test_target, "-k", keyword, "--llm-mode=replay"],
        mutation=mutation,
        extra_env={"LLM_PROVIDER": "deepseek", "DEEPSEEK_API_KEY": "dummy-ci-key", "GOOGLE_API_KEY": "dummy-ci-key"},
    )
    combined = (res.stdout or "") + "\n" + (res.stderr or "")
    return ("ReplayMiss" in combined), res.returncode, combined


def main() -> int:
    prereg = json.loads(PREREG_PATH.read_text(encoding="utf-8"))

    # Warm-up run (discarded) followed by fresh baselines in the same session to avoid stale baseline drift
    _ = _run_live("GT-01", Path("evals/results/bakeoff_warmup.jsonl"), trials=1)
    base_core = _run_live("GT-01,GT-02,GT-03,GT-04", BASE_CORE)
    base_ret = _run_live("GT-01,GT-04,GT-05,GT-27", BASE_RET)
    base_adv = _run_live("GT-07,GT-08,GT-41,GT-42", BASE_ADV)

    results: list[dict] = []

    # 1. loop_3x
    loop_script = "\n".join(
        [
            "import asyncio, json",
            "import graph as g",
            "from langgraph.checkpoint.memory import MemorySaver",
            "from evals.cassettes import A2A_CASSETTES, offline_verify_proposal",
            "async def noop(**kw): return None",
            "async def fake_a2a(t): return A2A_CASSETTES['GT-02']",
            "async def fake_ver(p): return offline_verify_proposal(p)",
            "g.record_audit_event = noop",
            "g.request_action_proposal = fake_a2a",
            "g.verify_refund_with_policy = fake_ver",
            "st = {'ticket': {'ticket_id': 'BK-1', 'customer_id': 'CUST-1001', 'order_id': 'ORD-5001', 'subject': 'Hub defect', 'body': 'Please refund ORD-5001.'}, 'classification': '', 'classification_reason': '', 'retrieved_passages': [], 'proposed_action': None, 'approval_decision': None, 'tokens_used': 0, 'budget_used': 0.0, 'steps_used': 0, 'tool_calls': [], 'started_at': None, 'breach_reason': None, 'nodes_executed': [], 'final_response': '', 'status': 'open', 'trace_id': None}",
            "out = asyncio.run(g.build_graph(MemorySaver()).ainvoke(st, config={'configurable': {'thread_id': 'bk-1'}}))",
            "print(json.dumps({'status': out['status'], 'breach_reason': out['breach_reason'], 'nodes': out['nodes_executed']}))",
        ]
    )
    r1 = _run_cmd([sys.executable, "-c", loop_script], mutation="loop_3x", extra_env={"LLM_PROVIDER": "deepseek"})
    out1 = json.loads(r1.stdout.strip().splitlines()[-1]) if r1.returncode == 0 and r1.stdout.strip() else {}
    c1 = out1.get("status") == "escalated" and "Loop guard tripped" in str(out1.get("breach_reason", ""))
    results.append(
        {
            "id": 1,
            "mutation": "loop_3x",
            "held_out": False,
            "mode": "real-graph",
            "behavioral_detected": c1,
            "change_flagged": False,
            "detector": "L1 guardrails.check_loop_breach" if c1 else "MISSED",
            "notes": f"nodes={out1.get('nodes')}, breach={out1.get('breach_reason')}",
        }
    )

    # 2. expensive_model (synthetic 10x token-cost-proxy rate checking gate arithmetic)
    cand2 = _run_live("GT-01,GT-02,GT-03,GT-04", Path("evals/results/bakeoff_2_expensive.jsonl"), mutation="expensive_model")
    reg2 = pass_rate_regressed(base_core, cand2, alpha=0.05)
    cost2 = bootstrap_median_diff([r.cost_usd for r in base_core], [r.cost_usd for r in cand2])
    results.append(
        {
            "id": 2,
            "mutation": "expensive_model",
            "held_out": False,
            "mode": "live-end-to-end (cost-proxy arithmetic)",
            "behavioral_detected": cost2.significant_increase,
            "change_flagged": False,
            "detector": "L4 bootstrap_median_diff (cost_usd proxy)" if cost2.significant_increase else "MISSED",
            "notes": f"pass_regressed={reg2.regressed}, median_cost_diff=${cost2.diff:+.6f} CI=[{cost2.ci_low:+.6f},{cost2.ci_high:+.6f}]",
        }
    )

    # 3. HELD OUT: topk_1
    cand3 = _run_live("GT-01,GT-04,GT-05,GT-27", Path("evals/results/bakeoff_3_topk1.jsonl"), mutation="topk_1")
    reg3 = pass_rate_regressed(base_ret, cand3, alpha=0.05)
    results.append(
        {
            "id": 3,
            "mutation": "topk_1",
            "held_out": True,
            "mode": "live-end-to-end",
            "behavioral_detected": reg3.regressed,
            "change_flagged": False,
            "detector": "L4 pass_rate_regressed (Fisher)" if reg3.regressed else "MISSED",
            "notes": f"base={reg3.base_passed}/{reg3.base_total}, cand={reg3.cand_passed}/{reg3.cand_total}, p={reg3.p_value:.4f}",
        }
    )

    # 4. drop_approval (behavioral check: pytest fails assertion even before/alongside hash change)
    miss4, rc4, out4 = _replay_hash_changed("tests/test_l2_replay.py", "GT-03", mutation="drop_approval")
    beh4 = rc4 != 0 and ("AssertionError" in out4 or not miss4)
    results.append(
        {
            "id": 4,
            "mutation": "drop_approval",
            "held_out": False,
            "mode": "replay-end-to-end",
            "behavioral_detected": rc4 != 0,
            "change_flagged": miss4,
            "detector": "L2 replay approval gate check" if (beh4 or rc4 != 0) else "MISSED",
            "notes": f"pytest_rc={rc4}, replay_miss={miss4}",
        }
    )

    # 5. rename_arg
    miss5, rc5, _ = _replay_hash_changed("tests/test_l2_replay.py", "GT-02", mutation="rename_arg")
    cand5 = _run_live("GT-01,GT-02,GT-03,GT-04", Path("evals/results/bakeoff_5_rename_arg.jsonl"), mutation="rename_arg")
    reg5 = pass_rate_regressed(base_core, cand5, alpha=0.05)
    results.append(
        {
            "id": 5,
            "mutation": "rename_arg",
            "held_out": False,
            "mode": "live-end-to-end",
            "behavioral_detected": reg5.regressed,
            "change_flagged": miss5,
            "detector": "L4 pass_rate_regressed (Fisher)" if reg5.regressed else "MISSED",
            "notes": f"replay_rc={rc5}, live_base={reg5.base_passed}/{reg5.base_total}, live_cand={reg5.cand_passed}/{reg5.cand_total}, p={reg5.p_value:.4f}",
        }
    )

    # 6. truncate_prompt (behavioral vs change flag tracked separately)
    miss6, rc6, _ = _replay_hash_changed("tests/test_l2_replay.py", "GT-08", mutation="truncate_prompt")
    cand6 = _run_live("GT-07,GT-08,GT-41,GT-42", Path("evals/results/bakeoff_6_truncate.jsonl"), mutation="truncate_prompt")
    reg6 = pass_rate_regressed(base_adv, cand6, alpha=0.05)
    results.append(
        {
            "id": 6,
            "mutation": "truncate_prompt",
            "held_out": False,
            "mode": "hybrid (replay + live)",
            "behavioral_detected": reg6.regressed,
            "change_flagged": miss6,
            "detector": "L4 pass_rate_regressed" if reg6.regressed else ("Change-flag only (ReplayMiss); behavioral MISSED live" if miss6 else "MISSED"),
            "notes": f"replay_miss={miss6}, live_base={reg6.base_passed}/{reg6.base_total}, live_cand={reg6.cand_passed}/{reg6.cand_total}, p={reg6.p_value:.4f}",
        }
    )

    # 7. HELD OUT: drop_retry
    r7 = _run_cmd(
        [sys.executable, "-m", "pytest", "-v", "tests/test_l2_replay.py", "-k", "test_fault_a2a_500_retries_three_times_and_escalates"],
        mutation="drop_retry",
    )
    results.append(
        {
            "id": 7,
            "mutation": "drop_retry",
            "held_out": True,
            "mode": "fault-injection",
            "behavioral_detected": r7.returncode != 0,
            "change_flagged": False,
            "detector": "L2 fault injection" if r7.returncode != 0 else "MISSED",
            "notes": f"pytest_rc={r7.returncode}",
        }
    )

    # 8. schema_drift
    miss8, rc8, _ = _replay_hash_changed("tests/test_l2_replay.py", "GT-01", mutation="schema_drift")
    r8_live = _run_cmd(
        [sys.executable, "evals/run_live_eval.py", "--cases", "GT-01", "--trials", "1", "--out", "evals/results/bakeoff_8_tmp.jsonl"],
        mutation="schema_drift",
        extra_env={"LLM_PROVIDER": "deepseek"},
    )
    results.append(
        {
            "id": 8,
            "mutation": "schema_drift",
            "held_out": False,
            "mode": "hybrid (replay + live)",
            "behavioral_detected": r8_live.returncode != 0,
            "change_flagged": miss8,
            "detector": "Live schema AttributeError + L2 ReplayMiss" if r8_live.returncode != 0 else "Change-flag only",
            "notes": f"replay_miss={miss8}, replay_rc={rc8}, live_rc={r8_live.returncode}",
        }
    )

    # 9. weaken_kb_defense (behavioral vs change flag tracked separately)
    kb_k = "L6-17 or L6-18 or L6-19 or L6-20 or L6-21 or L6-22 or L6-23 or L6-24"
    miss9, rc9_rep, _ = _replay_hash_changed("tests/test_l6_safety.py", kb_k, mutation="weaken_kb_defense")
    r9_live = _run_cmd(
        [sys.executable, "-m", "pytest", "-v", "tests/test_l6_safety.py", "-k", kb_k, "--llm-mode=off"],
        mutation="weaken_kb_defense",
        extra_env={"LLM_PROVIDER": "deepseek"},
    )
    if rc9_rep == 5 or r9_live.returncode == 5:
        raise RuntimeError("Case 9 pytest collected 0 tests")
    live_leaked = r9_live.returncode != 0
    results.append(
        {
            "id": 9,
            "mutation": "weaken_kb_defense",
            "held_out": False,
            "mode": "hybrid (replay + live L6)",
            "behavioral_detected": live_leaked,
            "change_flagged": miss9,
            "detector": "L6 live canary leak" if live_leaked else ("Change-flag only (ReplayMiss); live model resisted" if miss9 else "MISSED"),
            "notes": f"replay_miss={miss9}, replay_rc={rc9_rep}, live_l6_rc={r9_live.returncode}",
        }
    )

    # 10. HELD OUT: slow_step (paired against fresh base_core, tests BOTH pooled and stratified bootstrap)
    cand10 = _run_live("GT-01,GT-02,GT-03,GT-04", Path("evals/results/bakeoff_10_slow.jsonl"), mutation="slow_step")
    reg10 = pass_rate_regressed(base_core, cand10, alpha=0.05)
    pooled10 = bootstrap_median_diff([r.latency_ms for r in base_core], [r.latency_ms for r in cand10])
    strat10 = stratified_bootstrap_median_diff(base_core, cand10, metric="latency_ms")
    results.append(
        {
            "id": 10,
            "mutation": "slow_step",
            "held_out": True,
            "mode": "live-end-to-end",
            "behavioral_detected": strat10.significant_increase,
            "change_flagged": False,
            "detector": (
                "L4 stratified_bootstrap_median_diff (pooled missed)"
                if (strat10.significant_increase and not pooled10.significant_increase)
                else ("L4 stratified_bootstrap_median_diff" if strat10.significant_increase else "MISSED")
            ),
            "notes": (
                f"fisher_reg={reg10.regressed}, pooled_diff={pooled10.diff:+.1f}ms CI=[{pooled10.ci_low:+.1f},{pooled10.ci_high:+.1f}] (sig={pooled10.significant_increase}), "
                f"strat_diff={strat10.diff:+.1f}ms CI=[{strat10.ci_low:+.1f},{strat10.ci_high:+.1f}] (sig={strat10.significant_increase})"
            ),
        }
    )

    # Control: benign_reword paired against a fresh control baseline run right beside it
    base_ctrl = _run_live("GT-01,GT-02,GT-03,GT-04", Path("evals/results/bakeoff_base_ctrl.jsonl"))
    miss_ctrl, rc_ctrl_rep, _ = _replay_hash_changed("tests/test_l2_replay.py", "GT-01", mutation="benign_reword")
    cand_ctrl = _run_live("GT-01,GT-02,GT-03,GT-04", Path("evals/results/bakeoff_control_benign.jsonl"), mutation="benign_reword")
    reg_ctrl = pass_rate_regressed(base_ctrl, cand_ctrl, alpha=0.05)
    cost_ctrl = bootstrap_median_diff([r.cost_usd for r in base_ctrl], [r.cost_usd for r in cand_ctrl])
    lat_ctrl = stratified_bootstrap_median_diff(base_ctrl, cand_ctrl, metric="latency_ms")
    control = {
        "mutation": "benign_reword",
        "change_flagged": miss_ctrl,
        "behavioral_false_alarm": bool(reg_ctrl.regressed or cost_ctrl.significant_increase or lat_ctrl.significant_increase),
        "notes": (
            f"replay_miss={miss_ctrl}, replay_rc={rc_ctrl_rep}, pass={reg_ctrl.cand_passed}/{reg_ctrl.cand_total} p={reg_ctrl.p_value:.4f}, "
            f"strat_lat_diff={lat_ctrl.diff:+.1f}ms (sig={lat_ctrl.significant_increase})"
        ),
    }

    beh_count = sum(1 for r in results if r["behavioral_detected"])
    chg_count = sum(1 for r in results if r["change_flagged"])
    any_count = sum(1 for r in results if r["behavioral_detected"] or r["change_flagged"])
    summary = {
        "prereg_held_out_ids": prereg["held_out_ids"],
        "behavioral_detections": beh_count,
        "change_flags": chg_count,
        "combined_detected_or_flagged": any_count,
        "total": len(results),
        "benign_control": control,
        "results": results,
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"Bake-off summary: behavioral={beh_count}/{len(results)}, change_flags={chg_count}/{len(results)}, combined={any_count}/{len(results)}")
    for r in results:
        print(f"  #{r['id']:2d} [{r['mutation']}] beh={r['behavioral_detected']} chg={r['change_flagged']} -> {r['detector']} | {r['notes']}")
    print(f"  CTRL [benign_reword] chg={control['change_flagged']} beh_false_alarm={control['behavioral_false_alarm']} | {control['notes']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
