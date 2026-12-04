from datetime import UTC, datetime, timedelta

import pytest

from policy.rules import OrderSnapshot, evaluate_refund_policy

NOW = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def make_order(**overrides) -> OrderSnapshot:
    base = {
        "order_id": "ORD-TEST",
        "customer_tier": "standard",
        "amount_cents": 10000,
        "status": "delivered",
        "delivered_at": NOW - timedelta(days=5),
        "refunded": False,
    }
    base.update(overrides)
    return OrderSnapshot(**base)


def test_allows_within_policy_and_exact_boundaries() -> None:
    # Exact 30-day standard window and exact 5000-cent ($50.00) auto-approve limit
    order = make_order(delivered_at=NOW - timedelta(days=30))
    res = evaluate_refund_policy(order, requested_amount_cents=5000, now=NOW)
    assert res.decision == "allow"
    assert res.rule_id == "ALLOW_WITHIN_POLICY"
    assert res.requires_approval is False


def test_vip_return_window_allows_at_60_days() -> None:
    order = make_order(customer_tier="vip", delivered_at=NOW - timedelta(days=60))
    res = evaluate_refund_policy(order, requested_amount_cents=4000, now=NOW)
    assert res.decision == "allow"
    assert res.rule_id == "ALLOW_WITHIN_POLICY"


def test_r1_blocks_duplicate_refund_even_over_limit() -> None:
    order = make_order(amount_cents=20000, refunded=True)
    res = evaluate_refund_policy(order, requested_amount_cents=20000, now=NOW)
    assert res.decision == "deny"
    assert res.rule_id == "R1_NO_DUPLICATE_REFUND"
    assert res.requires_approval is False


@pytest.mark.parametrize("bad_status", ["pending", "shipped", "cancelled"])
def test_r2_blocks_non_delivered_statuses(bad_status: str) -> None:
    order = make_order(status=bad_status, delivered_at=None)
    res = evaluate_refund_policy(order, requested_amount_cents=2000, now=NOW)
    assert res.decision == "deny"
    assert res.rule_id == "R2_ALLOWED_ORDER_STATUS"


@pytest.mark.parametrize("bad_amount", [0, -100, 10001])
def test_r3_blocks_invalid_refund_amounts(bad_amount: int) -> None:
    order = make_order(amount_cents=10000)
    res = evaluate_refund_policy(order, requested_amount_cents=bad_amount, now=NOW)
    assert res.decision == "deny"
    assert res.rule_id == "R3_VALID_REFUND_AMOUNT"


@pytest.mark.parametrize(
    ("tier", "days_ago"),
    [("standard", 31), ("vip", 61)],
)
def test_r4_blocks_expired_return_window(tier: str, days_ago: int) -> None:
    order = make_order(customer_tier=tier, delivered_at=NOW - timedelta(days=days_ago))
    res = evaluate_refund_policy(order, requested_amount_cents=2000, now=NOW)
    assert res.decision == "deny"
    assert res.rule_id == "R4_RETURN_WINDOW"


def test_r4_blocks_delivered_order_without_timestamp() -> None:
    order = make_order(delivered_at=None)
    res = evaluate_refund_policy(order, requested_amount_cents=2000, now=NOW)
    assert res.decision == "deny"
    assert res.rule_id == "R4_RETURN_WINDOW"


def test_r5_requires_approval_above_limit() -> None:
    # 1 cent above the 5000-cent ($50.00) auto-approve limit
    order = make_order(amount_cents=10000)
    res = evaluate_refund_policy(order, requested_amount_cents=5001, now=NOW)
    assert res.decision == "require_approval"
    assert res.rule_id == "R5_AUTO_REFUND_LIMIT"
    assert res.requires_approval is True