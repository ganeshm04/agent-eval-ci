import argparse
import asyncio
import json
from pathlib import Path

from agent_eval_stats.core import (
    bootstrap_median_diff,
    pass_rate_regressed,
    stratified_bootstrap_median_diff,
    wilson,
)

from evals.run_live_eval import _load_cases, _run_case_trial

OUT_PATH = Path("evals/results/real_aa_summary.json")


async def _run_suite_once(cases: list) -> list:
    sem = asyncio.Semaphore(4)

    async def one(case, t_idx: int):
        async with sem:
            rec, _ = await _run_case_trial(case, t_idx, "v1")
            return rec

    tasks = [one(case, t) for case in cases for t in range(5)]
    return await asyncio.gather(*tasks)


def main() -> int:
    parser = argparse.ArgumentParser(description="Empirical A/A check with warm-up discard and independent pairs.")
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
        # Discard 1 warm-up run to eliminate cold-start connection/pool latency bias
        _ = await _run_suite_once(cases)

        for r_idx in range(1, args.runs + 1):
            base_i = await _run_suite_once(cases)
            cand_i = await _run_suite_once(cases)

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
        "trials_per_side": len(cases) * 5,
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
    print(
        f"Independent A/A summary: {any_blocks}/{args.runs} blocked ({summary['empirical_false_alarm_rate']:.1%}), "
        f"wilson_95={summary['wilson_95ci']}, zero_bound={upper_rule_of_zero}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
