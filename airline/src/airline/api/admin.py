from __future__ import annotations

import asyncio
import os
from datetime import date

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from psycopg_pool import AsyncConnectionPool

from ..catalog_router import CatalogRouter
from ..cluster_config import load_settings
from ..db import fetch_all, fetch_one
from ..seats import availability
from .common import ApiError, booking_payload, commit_latency_snapshot, get_catalog_router, get_pool

router = APIRouter()


class CatalogTopologyRequest(BaseModel):
    active_nodes: list[str] = Field(min_length=1, max_length=8)


@router.get("/admin/stats")
async def stats(pool: AsyncConnectionPool = Depends(get_pool)) -> dict:
    async with pool.connection() as conn:
        counts = await fetch_one(
            conn,
            """
            SELECT
                COUNT(*) FILTER (WHERE status = 'confirmed')::integer AS bookings_confirmed,
                COUNT(*) FILTER (WHERE status = 'cancelled')::integer AS bookings_cancelled,
                COALESCE(SUM(passenger_count) FILTER (WHERE status = 'confirmed'), 0)::integer
                    AS seats_sold,
                COALESCE(SUM(total_cents) FILTER (WHERE status = 'confirmed'), 0)::bigint
                    AS revenue_cents
            FROM bookings
            """,
        )
        holds = await fetch_one(
            conn,
            """
            SELECT COUNT(*)::integer AS active_holds,
                   COALESCE(SUM(passengers), 0)::integer AS seats_held
            FROM holds
            WHERE status = 'active' AND expires_at > clock_timestamp()
            """,
        )
    return {**counts, **holds}


@router.get("/admin/flights/{flight_id}")
async def flight(
    flight_id: str,
    pool: AsyncConnectionPool = Depends(get_pool),
) -> dict:
    async with pool.connection() as conn:
        row = await fetch_one(
            conn,
            "SELECT flight_id FROM flights WHERE flight_id = %s",
            (flight_id,),
        )
        if row is None:
            raise ApiError(404, "not_found", "flight not found")
        counts = await availability(conn, [flight_id])
    return {"flight_id": flight_id, **counts[flight_id]}


@router.get("/admin/catalog/topology")
async def catalog_topology(
    catalog_router: CatalogRouter = Depends(get_catalog_router),
) -> dict:
    snapshot = catalog_router.snapshot
    return {
        "generation": snapshot.generation,
        "active_nodes": list(snapshot.active_nodes),
        "partition_key": "year",
        "year_nodes": snapshot.year_nodes,
        "flight_counts": snapshot.flight_counts,
    }


@router.post("/admin/catalog/rebalance")
async def rebalance_catalog(
    request: CatalogTopologyRequest,
    catalog_router: CatalogRouter = Depends(get_catalog_router),
) -> dict:
    settings = load_settings()
    minimum_nodes = (
        settings.catalog.automatic_minimum_nodes
        if settings.catalog.mode == "automatic"
        else settings.catalog.minimum_nodes
    )
    if not minimum_nodes <= len(request.active_nodes) <= settings.catalog.maximum_nodes:
        raise ApiError(
            422,
            "invalid_node_count",
            f"active catalog node count must be between {minimum_nodes} and "
            f"{settings.catalog.maximum_nodes}",
        )
    try:
        return await catalog_router.rebalance(request.active_nodes)
    except ValueError as exc:
        raise ApiError(422, "invalid_topology", str(exc)) from exc


@router.get("/admin/catalog/explain")
async def catalog_explain(
    origin: str = Query(..., min_length=3, max_length=3),
    destination: str = Query(..., min_length=3, max_length=3),
    date: date = Query(...),
    catalog_router: CatalogRouter = Depends(get_catalog_router),
) -> dict:
    try:
        return await catalog_router.explain_search(origin, destination, date)
    except ValueError as exc:
        raise ApiError(422, "invalid_search", str(exc)) from exc


@router.get("/admin/cluster/metrics")
async def cluster_metrics(request: Request) -> dict:
    return request.app.state.request_metrics.snapshot()


@router.get("/admin/cluster/commit-metrics")
async def commit_metrics(reset: bool = False) -> dict:
    """Commit-only wall time for successful write transactions on this API process."""
    import statistics

    snapshot = commit_latency_snapshot(reset=reset)
    ordered = sorted(snapshot["durations_ms"])
    result = {
        "count": len(ordered),
        "attempts": snapshot["attempts"],
        "failed_commits": snapshot["failures"],
        "average_ms": 0,
        "median_ms": 0,
        "p95_ms": 0,
    }
    if ordered:
        result.update(
            average_ms=round(statistics.fmean(ordered), 3),
            median_ms=round(statistics.median(ordered), 3),
            p95_ms=round(ordered[min(len(ordered) - 1, int(0.95 * len(ordered)))], 3),
        )
    return result


@router.get("/admin/cluster/replication")
async def replication_status(pool: AsyncConnectionPool = Depends(get_pool)) -> dict:
    async with pool.connection() as conn:
        settings = await fetch_one(
            conn,
            """
            SELECT current_setting('synchronous_standby_names') AS standby_names,
                   current_setting('synchronous_commit') AS synchronous_commit
            """,
        )
        standbys = await fetch_all(
            conn,
            """
            SELECT application_name, state, sync_state
            FROM pg_stat_replication
            ORDER BY application_name
            """,
        )
    return {
        "standby_names": settings["standby_names"],
        "synchronous_commit": settings["synchronous_commit"],
        "mode": "asynchronous" if not settings["standby_names"] else "synchronous",
        "standbys": standbys,
    }


@router.get("/admin/cluster/confirmed-booking-ids")
async def confirmed_booking_ids(
    pool: AsyncConnectionPool = Depends(get_pool),
) -> dict:
    """Return one statement-level snapshot of all confirmed booking IDs."""
    async with pool.connection() as conn:
        rows = await fetch_all(
            conn,
            "SELECT booking_id FROM bookings WHERE status = 'confirmed' ORDER BY booking_id",
        )
    ids = [row["booking_id"] for row in rows]
    return {"count": len(ids), "booking_ids": ids}


@router.get("/admin/bookings")
async def all_bookings(
    offset: int = Query(0, ge=0),
    limit: int = Query(500, ge=1, le=500),
    pool: AsyncConnectionPool = Depends(get_pool),
) -> dict:
    async with pool.connection() as conn:
        total_row = await fetch_one(conn, "SELECT COUNT(*)::integer AS total FROM bookings")
        rows = await fetch_all(
            conn,
            """
            SELECT *
            FROM bookings
            ORDER BY created_at, booking_id
            LIMIT %s OFFSET %s
            """,
            (limit, offset),
        )
    return {
        "total": int(total_row["total"]),
        "bookings": [booking_payload(row) for row in rows],
    }


@router.post("/admin/reset")
async def reset(pool: AsyncConnectionPool = Depends(get_pool)) -> dict:
    async with pool.connection() as conn:
        async with conn.transaction():
            await conn.execute("DELETE FROM idempotency_keys")
            await conn.execute("DELETE FROM bookings")
            await conn.execute("DELETE FROM holds")
    return {"status": "reset"}


@router.post("/admin/restart", status_code=202)
async def restart(pool: AsyncConnectionPool = Depends(get_pool)) -> JSONResponse:
    async with pool.connection() as conn:
        async with conn.transaction():
            await conn.execute(
                """
                INSERT INTO service_state (key, value)
                VALUES ('restart_requested_at', clock_timestamp())
                ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value
                """
            )

    asyncio.get_running_loop().call_later(0.5, os._exit, 1)
    return JSONResponse({"status": "restarting"}, status_code=202)
