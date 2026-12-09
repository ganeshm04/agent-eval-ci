FROM ghcr.io/astral-sh/uv:python3.11-bookworm-slim

WORKDIR /app

COPY services/action-agent/pyproject.toml services/action-agent/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY contracts ./contracts
COPY policy ./policy
COPY services/action-agent/main.py ./

EXPOSE 8003
CMD ["uv", "run", "--no-sync", "uvicorn", "main:a2a_app", "--host", "0.0.0.0", "--port", "8003"]