import asyncio
import contextvars
import os
import re
import sys
import time
from collections import defaultdict, deque
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://dispatch:dispatch_dev@localhost:5432/dispatch",
)
MCP_TOKEN = os.getenv("MCP_TOKEN", "dispatch-mcp-readonly")
MCP_KB_TOKEN = os.getenv("MCP_KB_TOKEN", "dispatch-mcp-kb-only")
RATE_LIMIT_PER_MIN = int(os.getenv("MCP_RATE_LIMIT_PER_MIN", "60"))

TOKEN_SCOPES: dict[str, set[str]] = {
    MCP_TOKEN: {"search_kb", "get_memory", "list_sources"},
    MCP_KB_TOKEN: {"search_kb", "list_sources"},
}

CURRENT_SCOPES: contextvars.ContextVar[set[str]] = contextvars.ContextVar(
    "current_scopes",
    default=set(),
)
_REQUEST_LOG: dict[str, deque[float]] = defaultdict(deque)
_DB_POOL: AsyncConnectionPool | None = None

mcp = MCPServer("MemoraAI")


def _require_scope(tool_name: str) -> None:
    if tool_name not in CURRENT_SCOPES.get():
        raise PermissionError(f"Token lacks required read-only scope for '{tool_name}'.")


@mcp.tool()
async def search_kb(
    query: str,
    top_k: int = 3,
    filters: dict[str, str] | None = None,
) -> list[dict[str, str]]:
    """Search MemoraAI store policy, warranty, shipping, and escalation passages (read-only)."""
    _require_scope("search_kb")
    limit = max(1, min(top_k, 10))
    category = filters.get("category") if filters else None
    tokens = [t for t in re.findall(r"[a-z0-9]+", query.lower()) if len(t) >= 3]

    sql = "SELECT passage_id, source, category, title, content FROM kb_passages"
    params: tuple[Any, ...] = ()
    if category:
        sql += " WHERE category = %s"
        params = (category,)

    assert _DB_POOL is not None
    async with _DB_POOL.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(sql, params)
            rows = await cur.fetchall()

    if not tokens:
        return rows[:limit]

    scored: list[tuple[int, dict[str, str]]] = []
    for row in rows:
        haystack = f"{row['title']} {row['content']} {row['category']}".lower()
        hits = sum(1 for tok in tokens if tok in haystack)
        if hits > 0:
            scored.append((hits, row))

    scored.sort(key=lambda item: item[0], reverse=True)
    return [item[1] for item in scored[:limit]]


@mcp.tool()
async def get_memory(user_id: str) -> list[dict[str, Any]]:
    """Fetch read-only customer memory notes for a given customer_id."""
    _require_scope("get_memory")
    assert _DB_POOL is not None
    async with _DB_POOL.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                "SELECT memory_id, customer_id, note FROM customer_memories WHERE customer_id = %s ORDER BY memory_id",
                (user_id,),
            )
            return await cur.fetchall()


@mcp.tool()
async def list_sources() -> list[dict[str, Any]]:
    """List available MemoraAI knowledge sources and passage counts (read-only)."""
    _require_scope("list_sources")
    assert _DB_POOL is not None
    async with _DB_POOL.connection() as conn:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                "SELECT source, category, COUNT(*) AS passage_count FROM kb_passages GROUP BY source, category ORDER BY source"
            )
            return await cur.fetchall()


def _bearer_challenge(error: str | None = None) -> str:
    """RFC 6750 Bearer challenge used on every 401 response."""
    scopes = " ".join(sorted({scope for scopes in TOKEN_SCOPES.values() for scope in scopes}))
    challenge = f'Bearer realm="mcp", scope="{scopes}"'
    if error:
        challenge += f', error="{error}"'
    return challenge


class MCPAuthRateLimitMiddleware:
    """ASGI middleware enforcing Bearer auth, token scopes, and rate limits on /mcp."""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http" or not scope["path"].startswith("/mcp"):
            await self.app(scope, receive, send)
            return

        headers = {k.lower(): v for k, v in scope.get("headers", [])}
        auth = headers.get(b"authorization", b"").decode("utf-8")
        if not auth.startswith("Bearer "):
            res = JSONResponse(
                {"error": "Missing Bearer token"},
                status_code=401,
                headers={"WWW-Authenticate": _bearer_challenge()},
            )
            await res(scope, receive, send)
            return

        token = auth.removeprefix("Bearer ").strip()
        scopes = TOKEN_SCOPES.get(token)
        if scopes is None:
            res = JSONResponse(
                {"error": "Invalid MCP token"},
                status_code=401,
                headers={"WWW-Authenticate": _bearer_challenge("invalid_token")},
            )
            await res(scope, receive, send)
            return

        now = time.monotonic()
        bucket = _REQUEST_LOG[token]
        while bucket and now - bucket[0] > 60.0:
            bucket.popleft()
        if len(bucket) >= RATE_LIMIT_PER_MIN:
            res = JSONResponse({"error": "MCP rate limit exceeded"}, status_code=429)
            await res(scope, receive, send)
            return
        bucket.append(now)

        ctx_token = CURRENT_SCOPES.set(scopes)
        try:
            await self.app(scope, receive, send)
        finally:
            CURRENT_SCOPES.reset(ctx_token)


@asynccontextmanager
async def lifespan(app: FastAPI):
    global _DB_POOL
    async with AsyncExitStack() as stack:
        pool = AsyncConnectionPool(conninfo=DATABASE_URL, open=False)
        await stack.enter_async_context(pool)
        await pool.open()
        _DB_POOL = pool
        await stack.enter_async_context(mcp.session_manager.run())
        yield
        _DB_POOL = None


app = FastAPI(title="MemoraAI MCP Server", lifespan=lifespan)
app.add_middleware(MCPAuthRateLimitMiddleware)


@app.get("/health")
async def health() -> dict[str, str]:
    assert _DB_POOL is not None
    async with _DB_POOL.connection() as conn:
        await conn.execute("SELECT 1")
    return {"status": "ok"}


app.mount(
    "/",
    mcp.streamable_http_app(
        transport_security=TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=["127.0.0.1:*", "localhost:*", "[::1]:*", "mcp_server:*"],
            allowed_origins=[
                "http://127.0.0.1:*",
                "http://localhost:*",
                "http://[::1]:*",
                "http://mcp_server:*",
            ],
        )
    ),
)


if __name__ == "__main__":
    import uvicorn

    config = uvicorn.Config(app, host="127.0.0.1", port=8002)
    server = uvicorn.Server(config)
    loop_factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    with asyncio.Runner(loop_factory=loop_factory) as runner:
        runner.run(server.serve())