import asyncio
import os
from typing import Any

import httpx
from a2a.client import A2ACardResolver, A2AClientError, ClientConfig, ClientFactory
from a2a.helpers import get_stream_response_text, new_text_message
from a2a.types.a2a_pb2 import Role, SendMessageRequest

from contracts.action import ActionProposal

ACTION_AGENT_URL = os.getenv("ACTION_AGENT_URL", "http://127.0.0.1:8003")


class ActionAgentUnavailableError(RuntimeError):
    """Raised when the remote A2A action agent fails or times out after retries."""


def _strip_json_fences(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        text = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:]).strip()
    return text


async def request_action_proposal(
    ticket: dict[str, Any],
    max_attempts: int = 3,
    timeout_sec: float = 15.0,
) -> ActionProposal:
    """Call the ADK Action Agent over A2A with retries and backoff, returning ActionProposal."""
    prompt = (
        f"Ticket ID: {ticket.get('ticket_id', '')}\n"
        f"Customer ID: {ticket.get('customer_id', '')}\n"
        f"Order ID (if supplied): {ticket.get('order_id') or 'check text'}\n"
        f"Subject: {ticket.get('subject', '')}\n"
        f"Body: {ticket.get('body', '')}"
    )

    if os.getenv("DISPATCH_BAKEOFF_MUTATION", "").strip() == "drop_retry":
        max_attempts = 1

    last_err: Exception | None = None
    for attempt in range(max_attempts):
        client = None
        try:
            async with httpx.AsyncClient(timeout=timeout_sec) as hc:
                card = await A2ACardResolver(
                    httpx_client=hc,
                    base_url=ACTION_AGENT_URL,
                ).get_agent_card()
                client = ClientFactory(
                    ClientConfig(streaming=False, httpx_client=hc)
                ).create(card)
                req = SendMessageRequest(
                    message=new_text_message(prompt, role=Role.ROLE_USER)
                )
                texts: list[str] = []
                async for event in client.send_message(req):
                    part = get_stream_response_text(event)
                    if part:
                        texts.append(part)
                if not texts:
                    raise ValueError("Empty response from action agent")
                return ActionProposal.model_validate_json(_strip_json_fences(texts[-1]))
        except (httpx.HTTPError, A2AClientError, TimeoutError, ValueError) as exc:
            last_err = exc
            if attempt < max_attempts - 1:
                await asyncio.sleep(0.5 * (2**attempt))
        finally:
            if client is not None:
                await client.close()

    raise ActionAgentUnavailableError(f"Action agent failed after {max_attempts} attempts: {last_err}")