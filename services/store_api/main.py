import asyncio
import sys

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request, status
from psycopg import AsyncConnection
from psycopg.errors import ForeignKeyViolation, UniqueViolation
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from schemas import OrderOut, RefundCreate, RefundOut

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://dispatch:dispatch_dev@localhost:5432/dispatch",
)
SCHEMA_PATH = Path(__file__).with_name("schema.sql")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    async with AsyncConnectionPool(conninfo=DATABASE_URL, open=False) as pool:
        await pool.open()
        async with pool.connection() as conn:
            await conn.execute(SCHEMA_PATH.read_text(encoding="utf-8"))
            await conn.commit()
        app.state.db_pool = pool
        yield


app = FastAPI(title="Dispatch Fake Store API", lifespan=lifespan)


async def get_conn(request: Request) -> AsyncIterator[AsyncConnection]:
    async with request.app.state.db_pool.connection() as conn:
        yield conn


@app.get("/health")
async def health(conn: AsyncConnection = Depends(get_conn)) -> dict[str, str]:
    await conn.execute("SELECT 1")
    return {"status": "ok"}


@app.get("/orders/{order_id}", response_model=OrderOut)
async def get_order(
    order_id: str,
    conn: AsyncConnection = Depends(get_conn),
) -> dict:
    sql = """
        SELECT
            o.order_id,
            o.customer_id,
            c.name AS customer_name,
            c.tier AS customer_tier,
            o.item_name,
            o.amount_cents,
            o.status,
            o.delivered_at,
            (r.refund_id IS NOT NULL) AS refunded
        FROM orders o
        JOIN customers c ON c.customer_id = o.customer_id
        LEFT JOIN refunds r ON r.order_id = o.order_id
        WHERE o.order_id = %s
    """
    async with conn.cursor(row_factory=dict_row) as cur:
        await cur.execute(sql, (order_id,))
        row = await cur.fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail=f"Order {order_id} not found")
    return row


@app.post("/refunds", status_code=status.HTTP_201_CREATED, response_model=RefundOut)
async def create_refund(
    payload: RefundCreate,
    conn: AsyncConnection = Depends(get_conn),
) -> dict:
    sql = """
        INSERT INTO refunds (order_id, amount_cents, reason, approved_by)
        VALUES (%s, %s, %s, %s)
        RETURNING refund_id, order_id, amount_cents, reason, approved_by, created_at
    """
    try:
        async with conn.cursor(row_factory=dict_row) as cur:
            await cur.execute(
                sql,
                (
                    payload.order_id,
                    payload.amount_cents,
                    payload.reason,
                    payload.approved_by,
                ),
            )
            row = await cur.fetchone()
        await conn.commit()
        return row
    except UniqueViolation:
        await conn.rollback()
        raise HTTPException(
            status_code=409,
            detail=f"Order {payload.order_id} is already refunded",
        )
    except ForeignKeyViolation:
        await conn.rollback()
        raise HTTPException(
            status_code=404,
            detail=f"Order {payload.order_id} not found",
        )


if __name__ == "__main__":
    import uvicorn

    config = uvicorn.Config(app, host="127.0.0.1", port=8001)
    server = uvicorn.Server(config)
    loop_factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    with asyncio.Runner(loop_factory=loop_factory) as runner:
        runner.run(server.serve())