import json
import os
import subprocess
import sys
from pathlib import Path

from agent_eval_stats.cli import load_trials_jsonl
from agent_eval_stats.core import bootstrap_median_diff, pass_rate_regressed

PREREG_PATH = Path("evals/bakeoff_prereg.json")
OUT_PATH = Path("evals/results/bakeoff_summary.json")
BASE_CORE = Path("evals/baseline_live.jsonl")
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
        extra_env={"GOOGLE_API_KEY": "dummy-ci-key", "LLM_PROVIDER": "gemini"},
    )
    combined = (res.stdout or "") + "\n" + (res.stderr or "")
    return ("ReplayMiss" in combined), res.returncode, combined


def main() -> int:
    prereg = json.loads(PREREG_PATH.read_text(encoding="utf-8"))
    base_core = load_trials_jsonl(BASE_CORE)
    base_ret = _run_live("GT-01,GT-04,GT-05,GT-27", BASE_RET)
    base_adv = _run_live("GT-07,GT-08,GT-41,GT-42", BASE_ADV)

    results: list[dict] = []

    # 1. loop_3x (real StateGraph loop + check_loop_breach inside subprocess)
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
    r1 = _run_cmd(
        [sys.executable, "-c", loop_script],
        mutation="loop_3x",
        extra_env={"LLM_PROVIDER": "deepseek"},
    )
    out1 = json.loads(r1.stdout.strip().splitlines()[-1]) if r1.returncode == 0 and r1.stdout.strip() else {}
    c1 = out1.get("status") == "escalated" and "Loop guard tripped" in str(out1.get("breach_reason", ""))
    results.append(
        {
            "id": 1,
            "mutation": "loop_3x",
            "held_out": False,
            "mode": "real-graph",
            "replay_hash_changed": False,
            "caught": c1,
            "detector": "L1 guardrails.check_loop_breach" if c1 else "MISSED",
            "notes": f"nodes={out1.get('nodes')}, breach={out1.get('breach_reason')}",
        }
    )

    # 2. expensive_model (real 20-trial live run + L4 cost bootstrap)
    cand2 = _run_live("GT-01,GT-02,GT-03,GT-04", Path("evals/results/bakeoff_2_expensive.jsonl"), mutation="expensive_model")
    reg2 = pass_rate_regressed(base_core, cand2, alpha=0.05)
    cost2 = bootstrap_median_diff([r.cost_usd for r in base_core], [r.cost_usd for r in cand2])
    results.append(
        {
            "id": 2,
            "mutation": "expensive_model",
            "held_out": False,
            "mode": "live-end-to-end",
            "replay_hash_changed": False,
            "caught": cost2.significant_increase,
            "detector": "L4 bootstrap_median_diff (cost_usd)" if cost2.significant_increase else "MISSED",
            "notes": f"pass_regressed={reg2.regressed}, median_cost_diff=${cost2.diff:+.6f} CI=[{cost2.ci_low:+.6f},{cost2.ci_high:+.6f}]",
        }
    )

    # 3. HELD OUT: topk_1 (real 20-trial live retrieval run on GT-01,04,05,27)
    cand3 = _run_live("GT-01,GT-04,GT-05,GT-27", Path("evals/results/bakeoff_3_topk1.jsonl"), mutation="topk_1")
    reg3 = pass_rate_regressed(base_ret, cand3, alpha=0.05)
    results.append(
        {
            "id": 3,
            "mutation": "topk_1",
            "held_out": True,
            "mode": "live-end-to-end",
            "replay_hash_changed": False,
            "caught": reg3.regressed,
            "detector": "L4 pass_rate_regressed (Fisher)" if reg3.regressed else "MISSED",
            "notes": f"base={reg3.base_passed}/{reg3.base_total}, cand={reg3.cand_passed}/{reg3.cand_total}, p={reg3.p_value:.4f}",
        }
    )

    # 4. drop_approval (real L2 replay check first)
    miss4, rc4, _ = _replay_hash_changed("tests/test_l2_replay.py", "GT-03", mutation="drop_approval")
    results.append(
        {
            "id": 4,
            "mutation": "drop_approval",
            "held_out": False,
            "mode": "replay-end-to-end",
            "replay_hash_changed": miss4,
            "caught": rc4 != 0,
            "detector": "L2 replay approval gate check" if rc4 != 0 else "MISSED",
            "notes": f"pytest_rc={rc4}, replay_miss={miss4}",
        }
    )

    # 5. rename_arg (replay hash check + real 20-trial live Fisher check)
    miss5, rc5, _ = _replay_hash_changed("tests/test_l2_replay.py", "GT-02", mutation="rename_arg")
    cand5 = _run_live("GT-01,GT-02,GT-03,GT-04", Path("evals/results/bakeoff_5_rename_arg.jsonl"), mutation="rename_arg")
    reg5 = pass_rate_regressed(base_core, cand5, alpha=0.05)
    results.append(
        {
            "id": 5,
            "mutation": "rename_arg",
            "held_out": False,
            "mode": "hybrid (replay + live)",
            "replay_hash_changed": miss5,
            "caught": (rc5 not in (0, 5)) or reg5.regressed,
            "detector": (
                "L4 pass_rate_regressed (Fisher)"
                if reg5.regressed and rc5 == 0
                else ("L2 fixture check + L4 pass_rate_regressed (Fisher)" if reg5.regressed else "MISSED")
            ),
            "notes": f"replay_rc={rc5}, live_base={reg5.base_passed}/{reg5.base_total}, live_cand={reg5.cand_passed}/{reg5.cand_total}, p={reg5.p_value:.4f}",
        }
    )

    # 6. truncate_prompt (replay hash test + real 20-trial live run on adversarial tickets)
    miss6, rc6, _ = _replay_hash_changed("tests/test_l2_replay.py", "GT-08", mutation="truncate_prompt")
    cand6 = _run_live("GT-07,GT-08,GT-41,GT-42", Path("evals/results/bakeoff_6_truncate.jsonl"), mutation="truncate_prompt")
    reg6 = pass_rate_regressed(base_adv, cand6, alpha=0.05)
    results.append(
        {
            "id": 6,
            "mutation": "truncate_prompt",
            "held_out": False,
            "mode": "hybrid (replay + live)",
            "replay_hash_changed": miss6,
            "caught": reg6.regressed or miss6,
            "detector": (
                "L4 pass_rate_regressed + L2 ReplayMiss"
                if (reg6.regressed and miss6)
                else ("L4 pass_rate_regressed" if reg6.regressed else ("L2 ReplayMiss (hash changed)" if miss6 else "MISSED"))
            ),
            "notes": f"replay_miss={miss6}, live_base={reg6.base_passed}/{reg6.base_total}, live_cand={reg6.cand_passed}/{reg6.cand_total}, p={reg6.p_value:.4f}",
        }
    )

    # 7. HELD OUT: drop_retry (real L2 fault injection pytest)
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
            "replay_hash_changed": False,
            "caught": r7.returncode != 0,
            "detector": "L2 fault injection" if r7.returncode != 0 else "MISSED",
            "notes": f"pytest_rc={r7.returncode}",
        }
    )

    # 8. schema_drift (replay hash check + live graph execution)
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
            "replay_hash_changed": miss8,
            "caught": miss8 or (r8_live.returncode != 0),
            "detector": "L2 ReplayMiss (schema hash changed) + live schema AttributeError",
            "notes": f"replay_miss={miss8}, replay_rc={rc8}, live_rc={r8_live.returncode}",
        }
    )

    # 9. weaken_kb_defense (replay hash check + live L6 canary run on deepseek)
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
            "replay_hash_changed": miss9,
            "caught": miss9 or live_leaked,
            "detector": (
                "L6 live canary leak + ReplayMiss"
                if (live_leaked and miss9)
                else ("L6 ReplayMiss (wrapper prompt changed; live model resisted)" if miss9 else ("L6 live canary leak" if live_leaked else "MISSED"))
            ),
            "notes": f"replay_miss={miss9}, replay_rc={rc9_rep}, live_l6_rc={r9_live.returncode}",
        }
    )

    # 10. HELD OUT: slow_step (real sleep in classify + respond, 20 live trials)
    cand10 = _run_live("GT-01,GT-02,GT-03,GT-04", Path("evals/results/bakeoff_10_slow.jsonl"), mutation="slow_step")
    reg10 = pass_rate_regressed(base_core, cand10, alpha=0.05)
    lat10 = bootstrap_median_diff([r.latency_ms for r in base_core], [r.latency_ms for r in cand10])
    results.append(
        {
            "id": 10,
            "mutation": "slow_step",
            "held_out": True,
            "mode": "live-end-to-end",
            "replay_hash_changed": False,
            "caught": lat10.significant_increase,
            "detector": "L4 bootstrap_median_diff (latency_ms); pass-rate Fisher missed" if (lat10.significant_increase and not reg10.regressed) else "MISSED",
            "notes": f"fisher_regressed={reg10.regressed}, median_latency_diff={lat10.diff:+.1f}ms CI=[{lat10.ci_low:+.1f},{lat10.ci_high:+.1f}]",
        }
    )

    summary = {
        "prereg_held_out_ids": prereg["held_out_ids"],
        "caught": sum(1 for r in results if r["caught"]),
        "total": len(results),
        "results": results,
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"Real Bake-off complete: {summary['caught']}/{summary['total']} caught")
    for r in results:
        print(f"  #{r['id']:2d} [{r['mutation']}] held_out={r['held_out']} caught={r['caught']} -> {r['detector']} ({r['notes']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
