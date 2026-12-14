FROM ghcr.io/astral-sh/uv:python3.11-bookworm-slim

WORKDIR /app/services/orchestrator

COPY packages/agent-eval-stats /app/packages/agent-eval-stats
COPY services/orchestrator/pyproject.toml services/orchestrator/uv.lock ./
ENV UV_HTTP_TIMEOUT=300 \
    UV_HTTP_RETRIES=5
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

COPY contracts ./contracts
COPY policy ./policy
COPY services/orchestrator/main.py services/orchestrator/graph.py services/orchestrator/mcp_client.py services/orchestrator/a2a_client.py services/orchestrator/safety.py services/orchestrator/guardrails.py services/orchestrator/audit_schema.sql services/orchestrator/telemetry.py ./

EXPOSE 8000
CMD ["uv", "run", "--no-sync", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]