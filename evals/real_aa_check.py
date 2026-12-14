import argparse
import asyncio
import json
import os
from pathlib import Path

from agent_eval_stats.core import (
    bootstrap_median_diff,
    pass_rate_regressed,
    stratified_bootstrap_median_diff,
    wilson,
)

from evals.run_live_eval import _load_cases, _run_case_trial

OUT_PATH = Path("evals/results/real_aa_summary.json")


async def _run_suite_once(cases: list, *, trials: int = 5, concurrency: int = 4) -> list:
    sem = asyncio.Semaphore(concurrency)

    async def one(case, t_idx: int):
        async with sem:
            rec, _ = await _run_case_trial(case, t_idx, "v1")
            return rec

    tasks = [one(case, t) for case in cases for t in range(trials)]
    return await asyncio.gather(*tasks)


def main() -> int:
    parser = argparse.ArgumentParser(description="Empirical A/A check with warm-up discard and independent pairs.")
    parser.add_argument("--golden", type=Path, default=Path("evals/golden_tickets.jsonl"))
    parser.add_argument("--runs", type=int, default=20)
    parser.add_argument("--limit", type=int, default=None, help="Number of golden cases to evaluate (default: GT-01..GT-04).")
    parser.add_argument("--trials", type=int, default=5, help="Trials per ticket per side.")
    parser.add_argument("--concurrency", type=int, default=4, help="Max concurrent in-flight trials.")
    parser.add_argument("--out", type=Path, default=OUT_PATH)
    parser.add_argument(
        "--slow-step-out",
        type=Path,
        default=None,
        help="Optional output JSON for a paired Case 10 (slow_step +700ms) check on the same ticket slice.",
    )
    args = parser.parse_args()

    all_cases = _load_cases(args.golden, args.limit)
    cases = all_cases if args.limit else [c for c in all_cases if c.case_id in {"GT-01", "GT-02", "GT-03", "GT-04"}]

    pass_blocks = 0
    cost_blocks = 0
    lat_blocks = 0
    any_blocks = 0
    details: list[dict] = []
    slow_summary: dict | None = None

    async def run_all() -> None:
        nonlocal pass_blocks, cost_blocks, lat_blocks, any_blocks, slow_summary
        # Discard 1 warm-up run to eliminate cold-start connection/pool latency bias
        _ = await _run_suite_once(cases, trials=1, concurrency=args.concurrency)

        if args.slow_step_out is not None:
            slow_base = await _run_suite_once(cases, trials=args.trials, concurrency=args.concurrency)
            prev_mut = os.environ.get("DISPATCH_BAKEOFF_MUTATION")
            os.environ["DISPATCH_BAKEOFF_MUTATION"] = "slow_step"
            try:
                slow_cand = await _run_suite_once(cases, trials=args.trials, concurrency=args.concurrency)
            finally:
                if prev_mut is None:
                    os.environ.pop("DISPATCH_BAKEOFF_MUTATION", None)
                else:
                    os.environ["DISPATCH_BAKEOFF_MUTATION"] = prev_mut
            reg_s = pass_rate_regressed(slow_base, slow_cand, alpha=0.05)
            pooled_s = bootstrap_median_diff([r.latency_ms for r in slow_base], [r.latency_ms for r in slow_cand])
            strat_s = stratified_bootstrap_median_diff(slow_base, slow_cand, metric="latency_ms")
            slow_summary = {
                "mutation": "slow_step",
                "cases": len(cases),
                "trials_per_case": args.trials,
                "total_trials_per_side": len(cases) * args.trials,
                "base_passed": reg_s.base_passed,
                "cand_passed": reg_s.cand_passed,
                "fisher_p": round(reg_s.p_value, 4),
                "pass_blocked": bool(reg_s.regressed),
                "pooled_latency_diff_ms": round(pooled_s.diff, 1),
                "pooled_latency_ci": [round(pooled_s.ci_low, 1), round(pooled_s.ci_high, 1)],
                "pooled_blocked": bool(pooled_s.significant_increase),
                "strat_latency_diff_ms": round(strat_s.diff, 1),
                "strat_latency_ci": [round(strat_s.ci_low, 1), round(strat_s.ci_high, 1)],
                "strat_blocked": bool(strat_s.significant_increase),
            }
            args.slow_step_out.parent.mkdir(parents=True, exist_ok=True)
            args.slow_step_out.write_text(json.dumps(slow_summary, indent=2) + "\n", encoding="utf-8")
            print(
                f"Case 10 (slow_step, {len(cases)}x{args.trials}): fisher_p={slow_summary['fisher_p']} "
                f"pooled={slow_summary['pooled_latency_diff_ms']:+.1f}ms CI={slow_summary['pooled_latency_ci']} sig={slow_summary['pooled_blocked']} | "
                f"strat={slow_summary['strat_latency_diff_ms']:+.1f}ms CI={slow_summary['strat_latency_ci']} sig={slow_summary['strat_blocked']}"
            )

        for r_idx in range(1, args.runs + 1):
            base_i = await _run_suite_once(cases, trials=args.trials, concurrency=args.concurrency)
            cand_i = await _run_suite_once(cases, trials=args.trials, concurrency=args.concurrency)

            reg = pass_rate_regressed(base_i, cand_i, alpha=0.05)
            cost = bootstrap_median_diff([r.cost_usd for r in base_i], [r.cost_usd for r in cand_i])
            lat = stratified_bootstrap_median_diff(base_i, cand_i, metric="latency_ms")

            pb = bool(reg.regressed)
            cb = bool(cost.significant_increase)
            lb = bool(lat.significant_increase)
            blocked = pb or cb or lb

            pass_blocks += int(pb)
            cost_blocks += int(cb)
            lat_blocks += int(lb)
            any_blocks += int(blocked)

            row = {
                "pair": r_idx,
                "base_passed": reg.base_passed,
                "cand_passed": reg.cand_passed,
                "total": reg.cand_total,
                "fisher_p": round(reg.p_value, 4),
                "pass_blocked": pb,
                "cost_diff": round(cost.diff, 6),
                "cost_blocked": cb,
                "strat_latency_diff_ms": round(lat.diff, 1),
                "strat_latency_ci": [round(lat.ci_low, 1), round(lat.ci_high, 1)],
                "latency_blocked": lb,
                "any_blocked": blocked,
            }
            details.append(row)
            print(
                f"A/A pair {r_idx:2d}/{args.runs}: base={reg.base_passed}/{reg.base_total} "
                f"cand={reg.cand_passed}/{reg.cand_total} cost_blk={cb} "
                f"strat_lat_diff={lat.diff:+.1f}ms lat_blk={lb} any={blocked}"
            )

    asyncio.run(run_all())
    lo, hi = wilson(any_blocks, args.runs)
    upper_rule_of_zero = round(1.0 - (0.05 ** (1.0 / args.runs)), 4) if any_blocks == 0 else None
    summary = {
        "independent_pairs": args.runs,
        "cases": len(cases),
        "trials_per_case": args.trials,
        "trials_per_side": len(cases) * args.trials,
        "pass_rate_blocks": pass_blocks,
        "cost_blocks": cost_blocks,
        "latency_blocks": lat_blocks,
        "total_any_blocks": any_blocks,
        "empirical_false_alarm_rate": round(any_blocks / args.runs, 4),
        "wilson_95ci": [round(lo, 4), round(hi, 4)],
        "one_sided_95_upper_bound_if_zero": upper_rule_of_zero,
        "details": details,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(
        f"Independent A/A summary: {any_blocks}/{args.runs} blocked ({summary['empirical_false_alarm_rate']:.1%}), "
        f"wilson_95={summary['wilson_95ci']}, zero_bound={upper_rule_of_zero}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
