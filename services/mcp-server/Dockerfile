FROM ghcr.io/astral-sh/uv:python3.11-bookworm-slim

WORKDIR /app

COPY services/mcp-server/pyproject.toml services/mcp-server/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY services/mcp-server/main.py ./

EXPOSE 8002
CMD ["uv", "run", "--no-sync", "uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8002"]