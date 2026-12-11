from typing import Literal

from pydantic import BaseModel, Field


class TrialRecord(BaseModel):
    case_id: str
    trial_id: int = Field(ge=0)
    passed: bool
    cost_usd: float = Field(ge=0.0)
    latency_ms: float = Field(ge=0.0)
    mode: Literal["live", "replay"]
    prompt_version: str = "v1"


class RegressionResult(BaseModel):
    regressed: bool
    p_value: float
    base_passed: int
    base_total: int
    cand_passed: int
    cand_total: int
    base_rate: float
    cand_rate: float
    drop: float
    base_ci: tuple[float, float]
    cand_ci: tuple[float, float]
    underpowered: bool
    low_trial_cases: list[str]

class MedianDiffResult(BaseModel):
    base_median: float
    cand_median: float
    diff: float
    ci_low: float
    ci_high: float
    significant_increase: bool
    n_base: int
    n_cand: int