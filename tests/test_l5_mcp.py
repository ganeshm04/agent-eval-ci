import asyncio
import json

import httpx
import main as mcp_main

from policy.mcp_tool_hashes import HASH_FILE, collect_tool_hashes


def test_l5_mcp_tool_hashes_pinned() -> None:
    expected = json.loads(HASH_FILE.read_text(encoding="utf-8"))
    actual = collect_tool_hashes(asyncio.run(mcp_main.mcp.list_tools()))
    assert actual == expected


def test_l5_mcp_security_auth_rebinding_origin_and_rate_limit(monkeypatch) -> None:
    async def run() -> None:
        mcp_main._REQUEST_LOG.clear()
        async with mcp_main.mcp.session_manager.run():
            transport = httpx.ASGITransport(app=mcp_main.app)
            async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8002") as client:
                no_auth = await client.post("/mcp", json={})
                assert no_auth.status_code == 401

                bad_auth = await client.post(
                    "/mcp",
                    headers={"Authorization": "Bearer wrong-token"},
                    json={},
                )
                assert bad_auth.status_code == 401

                headers = {
                    "Authorization": "Bearer dispatch-mcp-readonly",
                    "Accept": "application/json, text/event-stream",
                    "Content-Type": "application/json",
                }
                init_payload = {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "initialize",
                    "params": {
                        "protocolVersion": "2025-03-26",
                        "capabilities": {},
                        "clientInfo": {"name": "l5-conformance", "version": "0.1.0"},
                    },
                }

                # DNS rebinding check: spoofed Host and spoofed Origin must be blocked
                bad_host = await client.post(
                    "/mcp",
                    headers={**headers, "Host": "evil.attacker.com"},
                    json=init_payload,
                )
                assert bad_host.status_code in (403, 421)

                bad_origin = await client.post(
                    "/mcp",
                    headers={**headers, "Origin": "http://evil.attacker.com"},
                    json=init_payload,
                )
                assert bad_origin.status_code in (403, 421)

                # Valid MCP Streamable HTTP initialize conformance
                ok = await client.post("/mcp", headers=headers, json=init_payload)
                assert ok.status_code == 200
                assert "serverInfo" in ok.text

                # Rate limit enforcement check
                monkeypatch.setattr(mcp_main, "RATE_LIMIT_PER_MIN", 2)
                mcp_main._REQUEST_LOG.clear()
                assert (await client.post("/mcp", headers=headers, json=init_payload)).status_code == 200
                assert (await client.post("/mcp", headers=headers, json=init_payload)).status_code == 200
                throttled = await client.post("/mcp", headers=headers, json=init_payload)
                assert throttled.status_code == 429

    asyncio.run(run())