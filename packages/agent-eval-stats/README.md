# agent-eval-stats

Statistical CI gating and calibration utilities for LLM/agent evaluation pipelines.

## Why this package exists

Small eval suites make pass-rate regressions easy to misread:
- **Replay clones are not samples.** Replaying 50 deterministic cassette runs against a recorded prompt tells you nothing new statistically (`mode="replay"` trials count as `0` samples).
- **Exact `p = 0.0500` boundary.** With 3 live trials per side, `3/3` vs `0/3` yields exact two-sided/one-sided Fisher `p = 0.0500`. Using `< alpha - 1e-9` keeps 3-trial suites from blocking noisily, while marking runs below `20` pooled live trials or `< 5` trials per case as `underpowered`.
- **Skewed cost and latency.** API latency and token cost have heavy right tails, so we compare medians via deterministic percentile bootstrap rather than assuming normality.

## Install

```powershell
uv --project packages\agent-eval-stats sync
# Or add editable into another uv project:
uv --project services\orchestrator add --editable packages\agent-eval-stats
```

## CLI Usage

Input files are newline-delimited JSON matching `TrialRecord` (`case_id`, `trial_id`, `passed`, `cost_usd`, `latency_ms`, `mode`, `prompt_version`).

```powershell
agent-eval-stats compare baseline.jsonl candidate.jsonl --alpha 0.05 --min-drop 0.0
```

Exits `1` if the one-sided Fisher exact test detects a significant live pass-rate drop (`p < alpha - 1e-9` and `drop >= min_drop - 1e-9`), or `0` otherwise. Pass `--json` for machine-readable CI output.

## Python API

- `filter_live_trials(records)`: Drops `mode == "replay"` records before statistical tests.
- `wilson(k, n, z=1.959963984540054)`: Wilson score binomial confidence interval `(low, high)`.
- `pass_rate_regressed(base, cand, alpha=0.05, min_drop=0.0)`: Returns `RegressionResult` (Fisher `p_value`, Wilson CIs, `underpowered`, `low_trial_cases`).
- `bootstrap_median_diff(base_vals, cand_vals, n_boot=2000, alpha=0.05, seed=42)`: Deterministic percentile bootstrap CI for `median(cand) - median(base)`.
- `stratified_bootstrap_median_diff(base, cand, metric="latency_ms", n_boot=2000, alpha=0.05, seed=42)`: Within-`case_id` stratified bootstrap CI across overlapping cases, preventing between-case latency spread from masking within-case shifts.
- `min_detectable_drop(n_base, n_cand, p_base=0.90, alpha=0.05, power=0.80, n_sim=300, seed=42)`: Monte Carlo binary search for minimum detectable pass-rate drop at target power.
- `cohens_kappa(y1, y2)`: Chance-corrected inter-rater agreement for LLM-judge calibration.
- `false_alarm_rate(n_null_runs, n_base, n_cand, p_base=0.90, alpha=0.05, seed=42)`: Empirical false-positive rate under identical base/candidate pass rates.

## Tests

```powershell
uv --project packages\agent-eval-stats run python -m pytest -v packages\agent-eval-stats\tests\test_core.py
```
