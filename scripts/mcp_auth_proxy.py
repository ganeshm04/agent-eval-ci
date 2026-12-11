"""Dev/CI-only proxy that injects the static MCP Bearer token.

The official MCP conformance runner has no header option, so point it at this
proxy instead of the MCP server directly:

    uv --project services/orchestrator run python -m uvicorn mcp_auth_proxy:app \
        --app-dir scripts --host 127.0.0.1 --port 8004

    npx @modelcontextprotocol/conformance server \
        --url http://127.0.0.1:8004/mcp --scenario server-initialize
"""

from __future__ import annotations

import os
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse
from starlette.background import BackgroundTask

UPSTREAM = os.getenv("MCP_UPSTREAM", "http://127.0.0.1:8002").rstrip("/")
TOKEN = os.getenv("MCP_TOKEN", "dispatch-mcp-readonly")

HOP_BY_HOP = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
}

client = httpx.AsyncClient(base_url=UPSTREAM, timeout=None)


@asynccontextmanager
async def lifespan(_: FastAPI):
    yield
    await client.aclose()


app = FastAPI(title="MCP auth proxy", lifespan=lifespan)


@app.api_route("/{path:path}", methods=["GET", "POST", "DELETE", "OPTIONS"])
async def proxy(path: str, request: Request) -> StreamingResponse:
    headers = {
        key: value
        for key, value in request.headers.items()
        if key.lower() not in HOP_BY_HOP and key.lower() not in {"host", "content-length"}
    }
    headers["authorization"] = f"Bearer {TOKEN}"

    upstream_request = client.build_request(
        request.method,
        f"/{path}",
        headers=headers,
        content=await request.body(),
        params=request.query_params,
    )
    upstream = await client.send(upstream_request, stream=True)
    response_headers = {
        key: value
        for key, value in upstream.headers.items()
        if key.lower() not in HOP_BY_HOP and key.lower() not in {"content-length"}
    }
    return StreamingResponse(
        upstream.aiter_raw(),
        status_code=upstream.status_code,
        headers=response_headers,
        background=BackgroundTask(upstream.aclose),
    )
