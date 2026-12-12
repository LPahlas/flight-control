from __future__ import annotations

from datetime import datetime
from threading import Lock
from typing import TYPE_CHECKING

from fastapi import Request
from fastapi.responses import JSONResponse
from psycopg_pool import AsyncConnectionPool

from flightcontrol import catalog

if TYPE_CHECKING:
    from ..catalog_router import CatalogRouter


_COMMIT_LATENCIES_MS: list[float] = []
_COMMIT_LATENCIES_LOCK = Lock()
_COMMIT_LATENCY_SAMPLE_LIMIT = 5000
_COMMIT_ATTEMPTS = 0
_COMMIT_FAILURES = 0


def record_commit_latency(duration_ms: float | None) -> None:
    global _COMMIT_ATTEMPTS, _COMMIT_FAILURES
    with _COMMIT_LATENCIES_LOCK:
        _COMMIT_ATTEMPTS += 1
        if duration_ms is None:
            _COMMIT_FAILURES += 1
            return
        _COMMIT_LATENCIES_MS.append(duration_ms)
        if len(_COMMIT_LATENCIES_MS) > _COMMIT_LATENCY_SAMPLE_LIMIT:
            del _COMMIT_LATENCIES_MS[: len(_COMMIT_LATENCIES_MS) - _COMMIT_LATENCY_SAMPLE_LIMIT]


def commit_latency_snapshot(*, reset: bool = False) -> dict:
    global _COMMIT_ATTEMPTS, _COMMIT_FAILURES
    with _COMMIT_LATENCIES_LOCK:
        snapshot = {
            "durations_ms": list(_COMMIT_LATENCIES_MS),
            "attempts": _COMMIT_ATTEMPTS,
            "failures": _COMMIT_FAILURES,
        }
        if reset:
            _COMMIT_LATENCIES_MS.clear()
            _COMMIT_ATTEMPTS = 0
            _COMMIT_FAILURES = 0
        return snapshot


class ApiError(Exception):
    def __init__(self, status_code: int, code: str, detail: str = "") -> None:
        super().__init__(detail or code)
        self.status_code = status_code
        self.code = code
        self.detail = detail


def error_response(status_code: int, code: str, detail: str = "") -> JSONResponse:
    return JSONResponse(
        {"error": code, "detail": detail},
        status_code=status_code,
    )


def get_pool(request: Request) -> AsyncConnectionPool:
    return request.app.state.pool


def get_catalog_router(request: Request) -> CatalogRouter:
    return request.app.state.catalog_router


def booking_payload(row: dict) -> dict:
    created_at: datetime = row["created_at"]
    return {
        "booking_id": row["booking_id"],
        "status": row["status"],
        "itinerary_id": row["itinerary_id"],
        "flight_ids": list(row["flight_ids"]),
        "passengers": row["passengers"],
        "total_cents": int(row["total_cents"]),
        "created_at": catalog.iso(created_at),
    }
