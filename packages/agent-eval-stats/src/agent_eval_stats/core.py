import math
import random
from collections import Counter
from collections.abc import Sequence
from statistics import median

from scipy.stats import binom, fisher_exact

from agent_eval_stats.models import MedianDiffResult, RegressionResult, TrialRecord

MIN_POOLED_LIVE_TRIALS = 20
MIN_LIVE_TRIALS_PER_CASE = 5
FLOAT_TOL = 1e-9


def filter_live_trials(records: list[TrialRecord]) -> list[TrialRecord]:
    """Keep only live trials; replay clones always count as 0 statistical samples."""
    return [r for r in records if r.mode == "live"]


def wilson(k: int, n: int, z: float = 1.959963984540054) -> tuple[float, float]:
    """Compute the Wilson score confidence interval (low, high) for k passes out of n."""
    if n <= 0:
        raise ValueError("n must be positive")
    if k < 0 or k > n:
        raise ValueError("k must satisfy 0 <= k <= n")
    p = k / n
    z2 = z * z
    denom = 1.0 + z2 / n
    center = (p + z2 / (2.0 * n)) / denom
    margin = (z * math.sqrt((p * (1.0 - p) + z2 / (4.0 * n)) / n)) / denom
    return (max(0.0, center - margin), min(1.0, center + margin))


def _low_trial_case_ids(records: list[TrialRecord]) -> list[str]:
    counts = Counter(r.case_id for r in records)
    return sorted(cid for cid, cnt in counts.items() if cnt < MIN_LIVE_TRIALS_PER_CASE)


def pass_rate_regressed(
    base: list[TrialRecord],
    cand: list[TrialRecord],
    alpha: float = 0.05,
    min_drop: float = 0.0,
) -> RegressionResult:
    """One-sided Fisher test on live trials only: blocks strictly when p < alpha and drop >= min_drop."""
    live_base = filter_live_trials(base)
    live_cand = filter_live_trials(cand)
    n_base = len(live_base)
    n_cand = len(live_cand)
    if n_base == 0 or n_cand == 0:
        raise ValueError("Cannot evaluate regression without live trials in both runs.")

    k_base = sum(1 for r in live_base if r.passed)
    k_cand = sum(1 for r in live_cand if r.passed)
    table = [[k_base, n_base - k_base], [k_cand, n_cand - k_cand]]
    p_value = float(fisher_exact(table, alternative="greater").pvalue)

    base_rate = k_base / n_base
    cand_rate = k_cand / n_cand
    drop = base_rate - cand_rate
    underpowered = n_base < MIN_POOLED_LIVE_TRIALS or n_cand < MIN_POOLED_LIVE_TRIALS
    low_cases = sorted(set(_low_trial_case_ids(live_base)) | set(_low_trial_case_ids(live_cand)))

    regressed = (p_value < (alpha - FLOAT_TOL)) and (drop >= min_drop - FLOAT_TOL)
    return RegressionResult(
        regressed=regressed,
        p_value=p_value,
        base_passed=k_base,
        base_total=n_base,
        cand_passed=k_cand,
        cand_total=n_cand,
        base_rate=base_rate,
        cand_rate=cand_rate,
        drop=drop,
        base_ci=wilson(k_base, n_base),
        cand_ci=wilson(k_cand, n_cand),
        underpowered=underpowered,
        low_trial_cases=low_cases,
    )


def bootstrap_median_diff(
    base_vals: Sequence[float],
    cand_vals: Sequence[float],
    n_boot: int = 2000,
    alpha: float = 0.05,
    seed: int = 42,
) -> MedianDiffResult:
    """Bootstrap percentile CI for (median(cand) - median(base))."""
    if not base_vals or not cand_vals:
        raise ValueError("Both baseline and candidate sequences must be non-empty.")
    if n_boot <= 0:
        raise ValueError("n_boot must be positive.")

    rng = random.Random(seed)
    n_b, n_c = len(base_vals), len(cand_vals)
    diffs = sorted(
        median(rng.choices(cand_vals, k=n_c)) - median(rng.choices(base_vals, k=n_b))
        for _ in range(n_boot)
    )
    lo_idx = max(0, int((alpha / 2.0) * n_boot))
    hi_idx = min(n_boot - 1, int((1.0 - alpha / 2.0) * n_boot) - 1)
    base_med = float(median(base_vals))
    cand_med = float(median(cand_vals))
    ci_low = float(diffs[lo_idx])
    ci_high = float(diffs[hi_idx])

    return MedianDiffResult(
        base_median=base_med,
        cand_median=cand_med,
        diff=cand_med - base_med,
        ci_low=ci_low,
        ci_high=ci_high,
        significant_increase=ci_low > FLOAT_TOL,
        n_base=n_b,
        n_cand=n_c,
    )


def stratified_bootstrap_median_diff(
    base: list[TrialRecord],
    cand: list[TrialRecord],
    *,
    metric: str = "latency_ms",
    n_boot: int = 2000,
    alpha: float = 0.05,
    seed: int = 42,
) -> MedianDiffResult:
    """Within-case stratified bootstrap CI for mean across cases of (median(cand_c) - median(base_c))."""
    if metric not in ("latency_ms", "cost_usd"):
        raise ValueError("metric must be 'latency_ms' or 'cost_usd'")
    if n_boot <= 0:
        raise ValueError("n_boot must be positive.")

    live_base = filter_live_trials(base)
    live_cand = filter_live_trials(cand)
    base_by_case: dict[str, list[float]] = {}
    cand_by_case: dict[str, list[float]] = {}
    for r in live_base:
        base_by_case.setdefault(r.case_id, []).append(float(getattr(r, metric)))
    for r in live_cand:
        cand_by_case.setdefault(r.case_id, []).append(float(getattr(r, metric)))

    common = sorted(set(base_by_case) & set(cand_by_case))
    if not common:
        raise ValueError("No overlapping live case_ids between baseline and candidate.")

    rng = random.Random(seed)
    boot_diffs: list[float] = []
    for _ in range(n_boot):
        case_shifts = [
            median(rng.choices(cand_by_case[cid], k=len(cand_by_case[cid])))
            - median(rng.choices(base_by_case[cid], k=len(base_by_case[cid])))
            for cid in common
        ]
        boot_diffs.append(sum(case_shifts) / len(common))

    boot_diffs.sort()
    lo_idx = max(0, int((alpha / 2.0) * n_boot))
    hi_idx = min(n_boot - 1, int((1.0 - alpha / 2.0) * n_boot) - 1)
    base_meds = [median(base_by_case[cid]) for cid in common]
    cand_meds = [median(cand_by_case[cid]) for cid in common]
    base_est = float(sum(base_meds) / len(common))
    cand_est = float(sum(cand_meds) / len(common))
    ci_low = float(boot_diffs[lo_idx])
    ci_high = float(boot_diffs[hi_idx])

    return MedianDiffResult(
        base_median=base_est,
        cand_median=cand_est,
        diff=cand_est - base_est,
        ci_low=ci_low,
        ci_high=ci_high,
        significant_increase=ci_low > FLOAT_TOL,
        n_base=sum(len(base_by_case[cid]) for cid in common),
        n_cand=sum(len(cand_by_case[cid]) for cid in common),
    )


def _simulated_power(
    n_base: int,
    n_cand: int,
    p_base: float,
    p_cand: float,
    alpha: float,
    n_sim: int,
    seed: int,
) -> float:
    base_hits = binom.rvs(n_base, p_base, size=n_sim, random_state=seed)
    cand_hits = binom.rvs(n_cand, p_cand, size=n_sim, random_state=seed + 1)
    cutoff = alpha - FLOAT_TOL
    detected = sum(
        1
        for kb, kc in zip(base_hits, cand_hits, strict=True)
        if float(fisher_exact([[int(kb), n_base - int(kb)], [int(kc), n_cand - int(kc)]], alternative="greater").pvalue)
        < cutoff
    )
    return detected / n_sim


def min_detectable_drop(
    n_base: int,
    n_cand: int,
    p_base: float = 0.90,
    alpha: float = 0.05,
    power: float = 0.80,
    n_sim: int = 300,
    seed: int = 42,
) -> float:
    """Smallest pass-rate drop detected with target power using Monte Carlo Fisher exact tests."""
    if n_base <= 0 or n_cand <= 0:
        raise ValueError("Sample sizes must be positive.")
    if p_base <= 0.0:
        return 0.0

    lo, hi = 0.0, p_base
    for step in range(14):
        mid = (lo + hi) / 2.0
        est_power = _simulated_power(
            n_base,
            n_cand,
            p_base,
            max(0.0, p_base - mid),
            alpha,
            n_sim,
            seed + step * 101,
        )
        if est_power >= power:
            hi = mid
        else:
            lo = mid
    return round(hi, 4)


def cohens_kappa(y1: Sequence[bool | int], y2: Sequence[bool | int]) -> float:
    """Compute Cohen's kappa agreement beyond chance between two label sequences."""
    if not y1 or len(y1) != len(y2):
        raise ValueError("Label sequences must be non-empty and equal length.")
    n = len(y1)
    po = sum(1 for a, b in zip(y1, y2, strict=True) if a == b) / n
    c1 = Counter(y1)
    c2 = Counter(y2)
    labels = set(c1) | set(c2)
    pe = sum((c1[lbl] / n) * (c2[lbl] / n) for lbl in labels)
    if pe >= 1.0 - FLOAT_TOL:
        return 1.0 if po >= 1.0 - FLOAT_TOL else 0.0
    return (po - pe) / (1.0 - pe)


def false_alarm_rate(
    n_null_runs: int,
    n_base: int,
    n_cand: int,
    p_base: float = 0.90,
    alpha: float = 0.05,
    seed: int = 42,
) -> float:
    """Empirical false-positive rate when baseline and candidate share the same true pass rate."""
    if n_null_runs <= 0:
        raise ValueError("n_null_runs must be positive.")
    return _simulated_power(n_base, n_cand, p_base, p_base, alpha, n_null_runs, seed)