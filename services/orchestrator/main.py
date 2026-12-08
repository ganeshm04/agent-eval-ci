import asyncio
import os
import sys
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel

from contracts.ticket import Ticket, TicketCreate
from graph import build_graph

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://dispatch:dispatch_dev@localhost:5432/dispatch",
)


class TicketCreateRequest(TicketCreate):
    ticket_id: str | None = None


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


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    async with AsyncConnectionPool(
        conninfo=DATABASE_URL,
        open=False,
        kwargs={"autocommit": True, "row_factory": dict_row},
    ) as pool:
        await pool.open()
        checkpointer = AsyncPostgresSaver(pool)
        await checkpointer.setup()
        app.state.graph = build_graph(checkpointer)
        yield


app = FastAPI(title="Dispatch Orchestrator API", lifespan=lifespan)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/tickets")
async def create_ticket(payload: TicketCreateRequest, request: Request) -> dict[str, Any]:
    ticket_id = payload.ticket_id or f"TKT-{uuid.uuid4().hex[:8]}"
    ticket = Ticket(ticket_id=ticket_id, **payload.model_dump(exclude={"ticket_id"}))
    initial_state = {
        "ticket": ticket.model_dump(mode="json"),
        "classification": "",
        "classification_reason": "",
        "retrieved_passages": [],
        "proposed_action": None,
        "approval_decision": None,
        "budget_used": 0.0,
        "nodes_executed": [],
        "final_response": "",
        "status": "open",
    }
    config = {"configurable": {"thread_id": ticket_id}}
    result = await request.app.state.graph.ainvoke(initial_state, config=config)
    return _format_result(ticket_id, result)


@app.get("/tickets/{ticket_id}")
async def get_ticket(ticket_id: str, request: Request) -> dict[str, Any]:
    config = {"configurable": {"thread_id": ticket_id}}
    snapshot = await request.app.state.graph.aget_state(config)
    if not snapshot.values:
        raise HTTPException(status_code=404, detail=f"Ticket {ticket_id} not found")
    return _format_result(ticket_id, snapshot.values, snapshot.next)


@app.post("/tickets/{ticket_id}/resume")
async def resume_ticket(ticket_id: str, request: Request) -> dict[str, Any]:
    config = {"configurable": {"thread_id": ticket_id}}
    snapshot = await request.app.state.graph.aget_state(config)
    if not snapshot.values:
        raise HTTPException(status_code=404, detail=f"Ticket {ticket_id} not found")
    result = await request.app.state.graph.ainvoke(None, config=config)
    return _format_result(ticket_id, result)


if __name__ == "__main__":
    import uvicorn

    config = uvicorn.Config(app, host="127.0.0.1", port=8000)
    server = uvicorn.Server(config)
    loop_factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    with asyncio.Runner(loop_factory=loop_factory) as runner:
        runner.run(server.serve())