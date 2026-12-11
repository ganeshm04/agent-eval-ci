import json
import os
import re
import time
from dataclasses import dataclass
from typing import Any

EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
PHONE_RE = re.compile(r"(?:\+?\d[\d\-\s().]{7,}\d)")
CARD_OR_SSN_RE = re.compile(r"\b(?:\d[ -]*?){13,19}\b|\b\d{3}-\d{2}-\d{4}\b")
# Attack markers that should never be written raw into an audit row.
SQL_INJECTION_RE = re.compile(
    r"(?i)\b(?:drop\s+table|truncate\s+table|delete\s+from|alter\s+table|union\s+select|insert\s+into)\b"
)


@dataclass(frozen=True)
class BudgetConfig:
    max_tokens: int = int(os.getenv("MAX_TOKENS_PER_TICKET", "12000"))
    max_cost_usd: float = float(os.getenv("MAX_COST_USD_PER_TICKET", "0.05"))
    max_steps: int = int(os.getenv("MAX_STEPS_PER_TICKET", "8"))
    max_wall_sec: float = float(os.getenv("MAX_WALL_SEC_PER_TICKET", "45.0"))
    loop_threshold: int = int(os.getenv("LOOP_THRESHOLD", "3"))


def redact_pii(text: str) -> str:
    """Replace PII and log-injection markers in text with placeholders."""
    cleaned = EMAIL_RE.sub("[EMAIL]", text)
    cleaned = CARD_OR_SSN_RE.sub("[ID_NUMBER]", cleaned)
    cleaned = PHONE_RE.sub("[PHONE]", cleaned)
    cleaned = SQL_INJECTION_RE.sub("[SQL_INJECTION]", cleaned)
    return cleaned


def redact_data(value: Any) -> Any:
    """Recursively redact PII across dicts, lists, and strings before logging."""
    if isinstance(value, str):
        return redact_pii(value)
    if isinstance(value, list):
        return [redact_data(v) for v in value]
    if isinstance(value, dict):
        return {k: redact_data(v) for k, v in value.items()}
    return value


def tool_call_signature(tool_name: str, args: dict[str, Any] | None = None) -> str:
    """Canonical string key for a tool invocation and its arguments."""
    canonical_args = json.dumps(args or {}, sort_keys=True, separators=(",", ":"))
    return f"{tool_name}:{canonical_args}"


def check_loop_breach(
    tool_history: list[str],
    threshold: int = 3,
) -> str | None:
    """Return a breach reason if the same tool+args signature appears >= threshold times."""
    counts: dict[str, int] = {}
    for sig in tool_history:
        counts[sig] = counts.get(sig, 0) + 1
        if counts[sig] >= threshold:
            return f"Loop guard tripped: '{sig}' called {counts[sig]} times."
    return None


def check_budget_breach(
    *,
    tokens_used: int,
    cost_usd: float,
    steps_used: int,
    started_at: float | None,
    config: BudgetConfig | None = None,
    now: float | None = None,
) -> str | None:
    """Check all four per-ticket resource limits; return breach reason or None."""
    cfg = config or BudgetConfig()
    if tokens_used > cfg.max_tokens:
        return f"Token budget exceeded: {tokens_used} > {cfg.max_tokens}"
    if cost_usd > cfg.max_cost_usd:
        return f"Dollar budget exceeded: ${cost_usd:.4f} > ${cfg.max_cost_usd:.4f}"
    if steps_used > cfg.max_steps:
        return f"Step budget exceeded: {steps_used} > {cfg.max_steps}"
    if started_at is not None:
        elapsed = (now if now is not None else time.time()) - started_at
        if elapsed > cfg.max_wall_sec:
            return f"Wall-time budget exceeded: {elapsed:.1f}s > {cfg.max_wall_sec:.1f}s"
    return None