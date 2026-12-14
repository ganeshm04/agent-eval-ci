import argparse
import asyncio
import json
from pathlib import Path

from agent_eval_stats.core import bootstrap_median_diff, pass_rate_regressed, wilson

from evals.run_live_eval import _load_cases, _run_case_trial

OUT_PATH = Path("evals/results/real_aa_summary.json")


async def _run_suite_once(cases: list, run_idx: int) -> list:
    sem = asyncio.Semaphore(4)

    async def one(case, t_idx: int):
        async with sem:
            rec, _ = await _run_case_trial(case, t_idx, "v1")
            return rec

    tasks = [one(case, t) for case in cases for t in range(5)]
    return await asyncio.gather(*tasks)


def main() -> int:
    parser = argparse.ArgumentParser(description="Empirical A/A check running unchanged suite N times through full gate.")
    parser.add_argument("--baseline", type=Path, default=Path("evals/baseline_live.jsonl"))
    parser.add_argument("--golden", type=Path, default=Path("evals/golden_tickets.jsonl"))
    parser.add_argument("--runs", type=int, default=20)
    args = parser.parse_args()

    cases = [c for c in _load_cases(args.golden, None) if c.case_id in {"GT-01", "GT-02", "GT-03", "GT-04"}]

    pass_blocks = 0
    cost_blocks = 0
    lat_blocks = 0
    any_blocks = 0
    details: list[dict] = []

    async def run_all() -> None:
        nonlocal pass_blocks, cost_blocks, lat_blocks, any_blocks
        # Record reference A run under identical concurrency harness so A/A compares like-for-like
        base = await _run_suite_once(cases, 0)
        for r_idx in range(1, args.runs + 1):
            cand = await _run_suite_once(cases, r_idx)
            reg = pass_rate_regressed(base, cand, alpha=0.05)
            cost = bootstrap_median_diff([r.cost_usd for r in base], [r.cost_usd for r in cand])
            lat = bootstrap_median_diff([r.latency_ms for r in base], [r.latency_ms for r in cand])

            pb = bool(reg.regressed)
            cb = bool(cost.significant_increase)
            lb = bool(lat.significant_increase)
            blocked = pb or cb or lb

            pass_blocks += int(pb)
            cost_blocks += int(cb)
            lat_blocks += int(lb)
            any_blocks += int(blocked)

            row = {
                "run": r_idx,
                "cand_passed": reg.cand_passed,
                "cand_total": reg.cand_total,
                "fisher_p": round(reg.p_value, 4),
                "pass_blocked": pb,
                "cost_diff": round(cost.diff, 6),
                "cost_blocked": cb,
                "latency_diff_ms": round(lat.diff, 1),
                "latency_blocked": lb,
                "any_blocked": blocked,
            }
            details.append(row)
            print(f"A/A run {r_idx:2d}/{args.runs}: pass={reg.cand_passed}/{reg.cand_total} cost_blk={cb} lat_blk={lb} any={blocked}")

    asyncio.run(run_all())
    lo, hi = wilson(any_blocks, args.runs)
    upper_rule_of_zero = round(1.0 - (0.05 ** (1.0 / args.runs)), 4) if any_blocks == 0 else None
    summary = {
        "runs": args.runs,
        "trials_per_run": len(cases) * 5,
        "pass_rate_blocks": pass_blocks,
        "cost_blocks": cost_blocks,
        "latency_blocks": lat_blocks,
        "total_any_blocks": any_blocks,
        "empirical_false_alarm_rate": round(any_blocks / args.runs, 4),
        "wilson_95ci": [round(lo, 4), round(hi, 4)],
        "one_sided_95_upper_bound_if_zero": upper_rule_of_zero,
        "details": details,
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"Empirical A/A summary: {any_blocks}/{args.runs} blocked ({summary['empirical_false_alarm_rate']:.1%}), wilson_95={summary['wilson_95ci']}, zero_bound={upper_rule_of_zero}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
