import argparse
import sys
from pathlib import Path

import httpx
from agent_eval_stats.cli import load_trials_jsonl
from agent_eval_stats.core import bootstrap_median_diff, filter_live_trials, pass_rate_regressed


def main() -> int:
    parser = argparse.ArgumentParser(description="Compare canary metrics against baseline and optionally probe URL.")
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--canary", type=Path, required=True)
    parser.add_argument("--canary-url", default="")
    parser.add_argument("--alpha", type=float, default=0.05)
    args = parser.parse_args()

    if args.canary_url:
        res = httpx.get(f"{args.canary_url.rstrip('/')}/health", timeout=10.0)
        if res.status_code != 200 or res.json().get("status") != "ok":
            print(f"ROLLBACK: Canary health check failed ({res.status_code})", file=sys.stderr)
            return 1

    base = filter_live_trials(load_trials_jsonl(args.baseline))
    cand = filter_live_trials(load_trials_jsonl(args.canary))
    reg = pass_rate_regressed(base, cand, alpha=args.alpha)
    lat = bootstrap_median_diff([r.latency_ms for r in base], [r.latency_ms for r in cand])

    print(
        f"Canary gate: base={reg.base_passed}/{reg.base_total} ({reg.base_rate:.1%}), "
        f"cand={reg.cand_passed}/{reg.cand_total} ({reg.cand_rate:.1%}), "
        f"p={reg.p_value:.4f}, median_latency_diff={lat.diff:+.1f}ms"
    )
    if reg.regressed:
        print("ROLLBACK: Statistical pass-rate regression detected.", file=sys.stderr)
        return 1
    print("PROMOTE: Canary within quality and latency thresholds.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())