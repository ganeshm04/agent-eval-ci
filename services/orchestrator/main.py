import asyncio
import os
import sys
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from telemetry import build_trace_url, current_trace_id_hex, get_tracer, init_telemetry, set_safe_attr

from fastapi import FastAPI, HTTPException, Request
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel

from contracts.ticket import Ticket, TicketCreate
from graph import build_graph
from langgraph.types import Command
from safety import get_ticket_audit_events, list_ticket_summaries, upsert_ticket_summary

AUDIT_SCHEMA_PATH = Path(__file__).with_name("audit_schema.sql")

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://dispatch:dispatch_dev@localhost:5432/dispatch",
)


class TicketCreateRequest(TicketCreate):
    ticket_id: str | None = None


class ApprovalDecisionRequest(BaseModel):
    approved: bool
    reviewer: str = "human:supervisor1"
    comment: str = ""

def _format_result(ticket_id: str, values: dict[str, Any], next_nodes: tuple = ()) -> dict[str, Any]:
    return {
        "ticket_id": ticket_id,
        "status": values.get("status", "open"),
        "classification": values.get("classification"),
        "classification_reason": values.get("classification_reason"),
        "nodes_executed": values.get("nodes_executed", []),
        "next": list(next_nodes),
        "final_response": values.get("final_response"),
    }


def _format_snapshot(ticket_id: str, snapshot: Any) -> dict[str, Any]:
    values = snapshot.values
    interrupts = getattr(snapshot, "interrupts", ())
    pending = interrupts[0].value if interrupts else None
    status = "awaiting_approval" if pending is not None else values.get("status", "open")
    tid = values.get("trace_id")
    return {
        "ticket_id": ticket_id,
        "status": status,
        "classification": values.get("classification"),
        "classification_reason": values.get("classification_reason"),
        "proposed_action": values.get("proposed_action"),
        "approval_decision": values.get("approval_decision"),
        "pending_approval": pending,
        "tokens_used": values.get("tokens_used", 0),
        "budget_used": values.get("budget_used", 0.0),
        "breach_reason": values.get("breach_reason"),
        "trace_id": tid,
        "trace_url": build_trace_url(tid),
        "nodes_executed": values.get("nodes_executed", []),
        "next": list(snapshot.next),
        "final_response": values.get("final_response"),
    }


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    init_telemetry()
    async with AsyncConnectionPool(
        conninfo=DATABASE_URL,
        open=False,
        kwargs={"autocommit": True, "row_factory": dict_row},
    ) as pool:
        await pool.open()
        async with pool.connection() as conn:
            await conn.execute(AUDIT_SCHEMA_PATH.read_text(encoding="utf-8"))
        checkpointer = AsyncPostgresSaver(pool)
        await checkpointer.setup()
        app.state.graph = build_graph(checkpointer)
        yield


app = FastAPI(title="Dispatch Orchestrator API", lifespan=lifespan)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.get("/tickets")
async def list_tickets() -> dict[str, Any]:
    return {"tickets": await list_ticket_summaries()}


async def _sync_summary(
    ticket_id: str,
    formatted: dict[str, Any],
    ticket: dict[str, Any],
    elapsed_ms: int,
    trace_id: str | None = None,
) -> None:
    await upsert_ticket_summary(
        ticket_id=ticket_id,
        customer_id=ticket.get("customer_id", "unknown"),
        subject=ticket.get("subject", ""),
        status=formatted["status"],
        classification=formatted["classification"],
        tokens_used=formatted["tokens_used"],
        cost_usd=formatted["budget_used"],
        latency_ms=elapsed_ms,
        prompt_version=ticket.get("prompt_version", "v1"),
        trace_id=trace_id,
    )


@app.post("/tickets")
async def create_ticket(payload: TicketCreateRequest, request: Request) -> dict[str, Any]:
    t0 = time.perf_counter()
    ticket_id = payload.ticket_id or f"TKT-{uuid.uuid4().hex[:8]}"
    ticket = Ticket(ticket_id=ticket_id, **payload.model_dump(exclude={"ticket_id"}))
    initial_state = {
        "ticket": ticket.model_dump(mode="json"),
        "classification": "",
        "classification_reason": "",
        "retrieved_passages": [],
        "proposed_action": None,
        "approval_decision": None,
        "tokens_used": 0,
        "budget_used": 0.0,
        "steps_used": 0,
        "tool_calls": [],
        "started_at": time.time(),
        "breach_reason": None,
        "nodes_executed": [],
        "final_response": "",
        "status": "open",
        "trace_id":None
    }
    config = {"configurable": {"thread_id": ticket_id}}
    existing = await request.app.state.graph.aget_state(config)
    if existing.values:
        raise HTTPException(status_code=409, detail=f"Ticket {ticket_id} already exists")
    
    with get_tracer().start_as_current_span("dispatch.ticket") as span:
        trace_id = current_trace_id_hex()
        set_safe_attr(span, "ticket.id", ticket_id)
        set_safe_attr(span, "prompt.version", ticket.prompt_version)
        await request.app.state.graph.ainvoke(
            {**initial_state, "trace_id": trace_id},
            config=config,
        )
        snap = await request.app.state.graph.aget_state(config)
        formatted = _format_snapshot(ticket_id, snap)
        set_safe_attr(span, "ticket.status", formatted["status"])
        set_safe_attr(span, "ticket.tokens", formatted["tokens_used"])
        set_safe_attr(span, "ticket.cost_usd", formatted["budget_used"])
    await _sync_summary(ticket_id, formatted, snap.values.get("ticket", {}), int((time.perf_counter() - t0) * 1000))
    return formatted

@app.get("/tickets/{ticket_id}")
async def get_ticket(ticket_id: str, request: Request) -> dict[str, Any]:
    config = {"configurable": {"thread_id": ticket_id}}
    snapshot = await request.app.state.graph.aget_state(config)
    if not snapshot.values:
        raise HTTPException(status_code=404, detail=f"Ticket {ticket_id} not found")
    formatted = _format_snapshot(ticket_id, snapshot)
    formatted["audit_events"] = await get_ticket_audit_events(ticket_id)
    return formatted


@app.post("/tickets/{ticket_id}/resume")
async def resume_ticket(ticket_id: str, request: Request) -> dict[str, Any]:
    t0 = time.perf_counter()
    config = {"configurable": {"thread_id": ticket_id}}
    snapshot = await request.app.state.graph.aget_state(config)
    if not snapshot.values:
        raise HTTPException(status_code=404, detail=f"Ticket {ticket_id} not found")
    await request.app.state.graph.ainvoke(None, config=config)
    snap = await request.app.state.graph.aget_state(config)
    formatted = _format_snapshot(ticket_id, snap)
    await _sync_summary(ticket_id, formatted, snap.values.get("ticket", {}), int((time.perf_counter() - t0) * 1000))
    return formatted


@app.post("/tickets/{ticket_id}/approve")
async def approve_ticket(
    ticket_id: str,
    payload: ApprovalDecisionRequest,
    request: Request,
) -> dict[str, Any]:
    t0 = time.perf_counter()
    config = {"configurable": {"thread_id": ticket_id}}
    snapshot = await request.app.state.graph.aget_state(config)
    if not snapshot.values:
        raise HTTPException(status_code=404, detail=f"Ticket {ticket_id} not found")
    if "approval" not in snapshot.next:
        raise HTTPException(status_code=409, detail=f"Ticket {ticket_id} is not awaiting approval")
    await request.app.state.graph.ainvoke(Command(resume=payload.model_dump()), config=config)
    snap = await request.app.state.graph.aget_state(config)
    formatted = _format_snapshot(ticket_id, snap)
    await _sync_summary(ticket_id, formatted, snap.values.get("ticket", {}), int((time.perf_counter() - t0) * 1000))
    return formatted

if __name__ == "__main__":
    import uvicorn

    config = uvicorn.Config(app, host="127.0.0.1", port=8000)
    server = uvicorn.Server(config)
    loop_factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    with asyncio.Runner(loop_factory=loop_factory) as runner:
        runner.run(server.serve())