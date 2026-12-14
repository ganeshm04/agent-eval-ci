from pathlib import Path

import pytest
from agent_eval_stats.cli import main as cli_main
from agent_eval_stats.core import (
    bootstrap_median_diff,
    cohens_kappa,
    false_alarm_rate,
    min_detectable_drop,
    pass_rate_regressed,
    stratified_bootstrap_median_diff,
    wilson,
)
from agent_eval_stats.models import TrialRecord


def _trials(passes: int, fails: int, *, mode: str = "live", prefix: str = "C") -> list[TrialRecord]:
    rows: list[TrialRecord] = []
    for i in range(passes):
        rows.append(
            TrialRecord(
                case_id=f"{prefix}-{i // 5}",
                trial_id=i % 5,
                passed=True,
                cost_usd=0.001,
                latency_ms=100.0,
                mode=mode,
            )
        )
    for j in range(fails):
        idx = passes + j
        rows.append(
            TrialRecord(
                case_id=f"{prefix}-{idx // 5}",
                trial_id=idx % 5,
                passed=False,
                cost_usd=0.001,
                latency_ms=100.0,
                mode=mode,
            )
        )
    return rows


def test_wilson_matches_phase0_reference_values() -> None:
    lo5, hi5 = wilson(5, 5)
    assert lo5 == pytest.approx(0.5655, abs=1e-4)
    assert hi5 == pytest.approx(1.0, abs=1e-4)

    lo20, hi20 = wilson(16, 20)
    assert lo20 == pytest.approx(0.5840, abs=1e-4)
    assert hi20 == pytest.approx(0.9193, abs=1e-4)


def test_fisher_0_05_boundary_3_of_3_vs_0_of_3_does_not_block() -> None:
    base = _trials(3, 0)
    cand = _trials(0, 3)
    res = pass_rate_regressed(base, cand, alpha=0.05)
    assert res.p_value == pytest.approx(0.05, abs=1e-9)
    assert res.regressed is False
    assert res.underpowered is True


def test_fisher_5_of_5_vs_0_of_5_detects_drop_and_flags_underpowered() -> None:
    res = pass_rate_regressed(_trials(5, 0), _trials(0, 5), alpha=0.05)
    assert res.p_value == pytest.approx(0.003968, abs=1e-4)
    assert res.regressed is True
    assert res.underpowered is True


def test_replay_trials_count_as_zero_samples() -> None:
    base = _trials(20, 0, mode="live")
    cand = _trials(20, 0, mode="live") + _trials(0, 50, mode="replay", prefix="REP")
    res = pass_rate_regressed(base, cand)
    assert res.cand_total == 20
    assert res.cand_passed == 20
    assert res.regressed is False
    assert res.underpowered is False

def test_cohens_kappa_matches_reference_tables() -> None:
    assert cohens_kappa([True, False, True, False], [True, False, True, False]) == pytest.approx(1.0)
    # 50/50 marginal split with 50% observed agreement equals chance -> kappa 0.0
    assert cohens_kappa([True, True, False, False], [True, False, True, False]) == pytest.approx(0.0)
    # 2x2 table: a=45, b=5, c=15, d=35 -> po=0.80, pe=0.50 -> kappa=0.60
    y1 = [True] * 50 + [False] * 50
    y2 = [True] * 45 + [False] * 5 + [True] * 15 + [False] * 35
    assert cohens_kappa(y1, y2) == pytest.approx(0.60, abs=1e-9)


def test_bootstrap_median_diff_detects_shift_and_ignores_identical() -> None:
    base = [10.0, 11.0, 12.0, 13.0, 14.0]
    shifted = [100.0, 101.0, 102.0, 103.0, 104.0]
    inc = bootstrap_median_diff(base, shifted)
    assert inc.diff == pytest.approx(90.0)
    assert inc.significant_increase is True

    same = bootstrap_median_diff(base, base)
    assert same.diff == pytest.approx(0.0)
    assert same.significant_increase is False


def test_min_detectable_drop_shrinks_with_more_samples_and_false_alarm_bounded() -> None:
    mdd_small = min_detectable_drop(20, 20, p_base=0.90, alpha=0.05, power=0.80)
    mdd_large = min_detectable_drop(200, 200, p_base=0.90, alpha=0.05, power=0.80)
    assert mdd_small > 0.20
    assert mdd_large < mdd_small

    far = false_alarm_rate(400, n_base=20, n_cand=20, p_base=0.90, alpha=0.05, seed=42)
    assert 0.0 <= far <= 0.05


def test_cli_compare_returns_nonzero_on_regression(tmp_path: Path) -> None:
    base_file = tmp_path / "base.jsonl"
    cand_ok = tmp_path / "cand_ok.jsonl"
    cand_bad = tmp_path / "cand_bad.jsonl"

    base_file.write_text("\n".join(r.model_dump_json() for r in _trials(20, 0)) + "\n", encoding="utf-8")
    cand_ok.write_text("\n".join(r.model_dump_json() for r in _trials(19, 1)) + "\n", encoding="utf-8")
    cand_bad.write_text("\n".join(r.model_dump_json() for r in _trials(10, 10)) + "\n", encoding="utf-8")

    assert cli_main(["compare", str(base_file), str(cand_ok)]) == 0
    assert cli_main(["compare", str(base_file), str(cand_bad)]) == 1


def test_stratified_bootstrap_catches_shift_when_pooled_is_swamped() -> None:
    base = [
        TrialRecord(case_id="FAST", trial_id=i, passed=True, cost_usd=0.0001, latency_ms=100.0 + i * 10, mode="live")
        for i in range(5)
    ] + [
        TrialRecord(case_id="SLOW", trial_id=i, passed=True, cost_usd=0.0001, latency_ms=5000.0 + i * 10, mode="live")
        for i in range(5)
    ]
    cand = [
        TrialRecord(case_id="FAST", trial_id=i, passed=True, cost_usd=0.0001, latency_ms=500.0 + i * 10, mode="live")
        for i in range(5)
    ] + [
        TrialRecord(case_id="SLOW", trial_id=i, passed=True, cost_usd=0.0001, latency_ms=5400.0 + i * 10, mode="live")
        for i in range(5)
    ]

    pooled = bootstrap_median_diff([r.latency_ms for r in base], [r.latency_ms for r in cand])
    strat = stratified_bootstrap_median_diff(base, cand, metric="latency_ms")

    assert pooled.significant_increase is False
    assert strat.significant_increase is True
    assert strat.diff == pytest.approx(400.0)