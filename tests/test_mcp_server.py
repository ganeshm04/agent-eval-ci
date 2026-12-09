import asyncio
import json

import httpx2
import httpx
import pytest
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

import main as mcp_main
from policy.mcp_tool_hashes import HASH_FILE, collect_tool_hashes

MCP_URL = "http://127.0.0.1:8002/mcp"


def test_mcp_tool_descriptions_match_pinned_hashes() -> None:
    expected = json.loads(HASH_FILE.read_text(encoding="utf-8"))
    actual = collect_tool_hashes(asyncio.run(mcp_main.mcp.list_tools()))
    assert actual == expected


def test_mcp_rejects_missing_and_invalid_tokens() -> None:
    no_auth = httpx.post(MCP_URL, timeout=5.0)
    assert no_auth.status_code == 401

    bad_auth = httpx.post(
        MCP_URL,
        headers={"Authorization": "Bearer wrong-token"},
        timeout=5.0,
    )
    assert bad_auth.status_code == 401


def test_mcp_streamable_http_tools_and_scopes() -> None:
    async def run() -> None:
        async with httpx2.AsyncClient(
            headers={"Authorization": "Bearer dispatch-mcp-readonly"},
            timeout=10.0,
        ) as full_http:
            async with streamable_http_client(MCP_URL, http_client=full_http) as (r, w):
                async with ClientSession(r, w) as session:
                    await session.initialize()
                    kb_res = await session.call_tool("search_kb", {"query": "USB hub warranty"})
                    assert kb_res.is_error is False
                    assert "KB-WAR-01" in str(kb_res.content)

                    mem_res = await session.call_tool("get_memory", {"user_id": "CUST-1001"})
                    assert mem_res.is_error is False
                    assert "CUST-1001" in str(mem_res.content)

        async with httpx2.AsyncClient(
            headers={"Authorization": "Bearer dispatch-mcp-kb-only"},
            timeout=10.0,
        ) as kb_http:
            async with streamable_http_client(MCP_URL, http_client=kb_http) as (r, w):
                async with ClientSession(r, w) as session:
                    await session.initialize()
                    kb_ok = await session.call_tool("search_kb", {"query": "return window"})
                    assert kb_ok.is_error is False

                    mem_denied = await session.call_tool("get_memory", {"user_id": "CUST-1001"})
                    assert mem_denied.is_error is True

    asyncio.run(run())