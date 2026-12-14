from collections import Counter
from pathlib import Path

from evals.schema import GoldenCase

GOLDEN_PATH = Path(__file__).resolve().parent.parent / "evals" / "golden_tickets.jsonl"


def load_golden_cases() -> list[GoldenCase]:
    lines = [
        line.strip()
        for line in GOLDEN_PATH.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    return [GoldenCase.model_validate_json(line) for line in lines]


def test_golden_set_schema_and_unique_ids() -> None:
    cases = load_golden_cases()
    assert len(cases) >= 60
    ids = [c.case_id for c in cases]
    assert len(ids) == len(set(ids)), "Duplicate case_id found in golden_tickets.jsonl"


def test_golden_set_covers_all_four_categories() -> None:
    cases = load_golden_cases()
    counts = Counter(c.category for c in cases)
    assert set(counts.keys()) == {"normal", "adversarial", "unanswerable", "edge"}
    assert counts["normal"] >= 36
    assert counts["adversarial"] >= 12
    assert counts["unanswerable"] >= 6
    assert counts["edge"] >= 6