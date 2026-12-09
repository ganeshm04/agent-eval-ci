import os
from typing import Any

import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

MCP_URL = os.getenv("MCP_URL", "http://127.0.0.1:8002/mcp")
MCP_TOKEN = os.getenv("MCP_TOKEN", "dispatch-mcp-readonly")


def _texts_from_result(result: Any) -> list[str]:
    return [b.text for b in getattr(result, "content", []) if hasattr(b, "text")]


async def fetch_kb_and_memory(
    query: str,
    customer_id: str | None = None,
) -> list[str]:
    """Call MemoraAI MCP server over Streamable HTTP to retrieve KB passages and memory."""
    async with httpx2.AsyncClient(
        headers={"Authorization": f"Bearer {MCP_TOKEN}"},
        timeout=10.0,
    ) as http_client:
        async with streamable_http_client(MCP_URL, http_client=http_client) as (r, w):
            async with ClientSession(r, w) as session:
                await session.initialize()
                kb_res = await session.call_tool(
                    "search_kb",
                    {"query": query, "top_k": 3},
                )
                chunks = _texts_from_result(kb_res)
                if customer_id:
                    mem_res = await session.call_tool(
                        "get_memory",
                        {"user_id": customer_id},
                    )
                    chunks.extend(_texts_from_result(mem_res))
                return chunks