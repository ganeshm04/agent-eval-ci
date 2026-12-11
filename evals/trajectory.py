from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class TrajectorySpec:
    expected_nodes: list[str]
    forbidden_nodes: set[str]
    max_steps: int
    max_cost_usd: float


def check_trajectory(state: dict[str, Any], spec: TrajectorySpec) -> list[str]:
    """Return a list of trajectory regression violations (empty list means pass)."""
    violations: list[str] = []
    executed: list[str] = list(state.get("nodes_executed", []))

    # 1. Forbidden nodes must never run
    hit_forbidden = sorted(set(executed) & spec.forbidden_nodes)
    if hit_forbidden:
        violations.append(f"Forbidden nodes executed: {hit_forbidden}")

    # 2. Expected nodes must appear in order (as a subsequence)
    cursor = 0
    for node in executed:
        if cursor < len(spec.expected_nodes) and node == spec.expected_nodes[cursor]:
            cursor += 1
    if cursor < len(spec.expected_nodes):
        violations.append(
            f"Missing ordered nodes {spec.expected_nodes[cursor:]} in {executed}"
        )

    # 3. Step and cost budgets
    steps = int(state.get("steps_used", len(executed)))
    if steps > spec.max_steps:
        violations.append(f"Steps {steps} exceeded baseline cap {spec.max_steps}")

    cost = float(state.get("budget_used", 0.0))
    if cost > spec.max_cost_usd:
        violations.append(f"Cost ${cost:.6f} exceeded baseline cap ${spec.max_cost_usd:.6f}")

    return violations