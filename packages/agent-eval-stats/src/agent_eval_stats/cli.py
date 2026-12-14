import argparse
import json
import sys
from pathlib import Path

from agent_eval_stats.core import (
    bootstrap_median_diff,
    filter_live_trials,
    min_detectable_drop,
    pass_rate_regressed,
    stratified_bootstrap_median_diff,
)
from agent_eval_stats.models import TrialRecord


def load_trials_jsonl(path: str | Path) -> list[TrialRecord]:
    """Load TrialRecord rows from a newline-delimited JSONL file."""
    records: list[TrialRecord] = []
    with Path(path).open(encoding="utf-8") as fh:
        for raw in fh:
            line = raw.strip()
            if line:
                records.append(TrialRecord.model_validate_json(line))
    return records


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="agent-eval-stats")
    sub = parser.add_subparsers(dest="command", required=True)

    cmp_p = sub.add_parser("compare", help="Compare baseline vs candidate JSONL trial logs")
    cmp_p.add_argument("baseline", type=Path)
    cmp_p.add_argument("candidate", type=Path)
    cmp_p.add_argument("--alpha", type=float, default=0.05)
    cmp_p.add_argument("--min-drop", type=float, default=0.0)
    cmp_p.add_argument("--json", action="store_true", dest="as_json")

    args = parser.parse_args(argv)
    if args.command == "compare":
        base = load_trials_jsonl(args.baseline)
        cand = load_trials_jsonl(args.candidate)
        live_base = filter_live_trials(base)
        live_cand = filter_live_trials(cand)

        reg = pass_rate_regressed(live_base, live_cand, alpha=args.alpha, min_drop=args.min_drop)
        cost = bootstrap_median_diff([r.cost_usd for r in live_base], [r.cost_usd for r in live_cand])
        lat = (
            stratified_bootstrap_median_diff(live_base, live_cand, metric="latency_ms")
            if (set(r.case_id for r in live_base) & set(r.case_id for r in live_cand))
            else bootstrap_median_diff([r.latency_ms for r in live_base], [r.latency_ms for r in live_cand])
        )
        mdd = min_detectable_drop(
            reg.base_total,
            reg.cand_total,
            p_base=reg.base_rate if reg.base_rate > 0.0 else 0.90,
            alpha=args.alpha,
        )

        if args.as_json:
            payload = {
                "regression": reg.model_dump(),
                "cost_usd": cost.model_dump(),
                "latency_ms": lat.model_dump(),
                "min_detectable_drop_80pct": mdd,
            }
            print(json.dumps(payload, indent=2))
        else:
            status = "REGRESSED" if reg.regressed else "OK"
            print(
                f"[{status}] base={reg.base_passed}/{reg.base_total} ({reg.base_rate:.1%}) "
                f"cand={reg.cand_passed}/{reg.cand_total} ({reg.cand_rate:.1%}) "
                f"p={reg.p_value:.4f} mdd@80%={mdd:.1%}"
            )
            print(
                f"median cost diff=${cost.diff:+.5f} CI=[{cost.ci_low:+.5f}, {cost.ci_high:+.5f}] | "
                f"median latency diff={lat.diff:+.1f}ms CI=[{lat.ci_low:+.1f}, {lat.ci_high:+.1f}]"
            )
            if reg.underpowered or reg.low_trial_cases:
                print(
                    f"WARNING underpowered={reg.underpowered} low_trial_cases={reg.low_trial_cases}",
                    file=sys.stderr,
                )
        return 1 if reg.regressed else 0
    return 0


if __name__ == "__main__":
    raise SystemExit(main())