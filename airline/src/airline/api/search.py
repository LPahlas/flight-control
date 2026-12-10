from __future__ import annotations

import time
from datetime import date

from fastapi import APIRouter, Depends, Query, Response
from psycopg_pool import AsyncConnectionPool

from flightcontrol import catalog, oracle

from ..catalog_router import CatalogRouter
from ..seats import availability
from .common import ApiError, get_catalog_router, get_pool

router = APIRouter()


@router.get("/search")
async def search(
    response: Response,
    origin: str = Query(..., min_length=3, max_length=3),
    destination: str = Query(..., min_length=3, max_length=3),
    date: date = Query(...),
    passengers: int = Query(1, ge=1, le=9),
    pool: AsyncConnectionPool = Depends(get_pool),
    catalog_router: CatalogRouter = Depends(get_catalog_router),
) -> dict:
    if origin not in catalog.AIRPORT_BY_CODE or destination not in catalog.AIRPORT_BY_CODE:
        raise ApiError(422, "unknown_airport", "origin and destination must be catalog airports")

    options, catalog_ms = await catalog_router.itineraries(
        origin, destination, date
    )
    if not options:
        response.headers["Server-Timing"] = (
            f"catalog;dur={catalog_ms:.3f}, availability;dur=0"
        )
        return {"itineraries": []}

    flight_ids = list(dict.fromkeys(f.flight_id for option in options for f in option.legs))
    availability_started = time.perf_counter()
    async with pool.connection() as conn:
        seats = await availability(conn, flight_ids)
    availability_ms = (time.perf_counter() - availability_started) * 1000
    response.headers["Server-Timing"] = (
        f"catalog;dur={catalog_ms:.3f}, "
        f"availability;dur={availability_ms:.3f}"
    )

    results = []
    for option in options:
        available = min(seats[f.flight_id]["seats_available"] for f in option.legs)
        if available < passengers:
            continue
        results.append(
            {
                "itinerary_id": option.itinerary_id,
                "flight_ids": [f.flight_id for f in option.legs],
                "departure": catalog.iso(option.departure),
                "arrival": catalog.iso(option.arrival),
                "stops": option.stops,
                "price_cents": option.base_fare_cents,
                "seats_available": available,
            }
        )

    return {"itineraries": results[: oracle.MAX_RESULTS]}
