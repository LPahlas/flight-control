from __future__ import annotations

from flightcontrol.catalog import Catalog
from flightcontrol import catalog, oracle

from .api.common import ApiError
from .cluster_config import load_settings


def resolve_itinerary(itinerary_id: str):
    flight_ids = itinerary_id.split("+")
    try:
        years = {
            int(flight_id.rsplit("-", 1)[1][:4])
            for flight_id in flight_ids
        }
    except (IndexError, ValueError):
        raise ApiError(404, "unknown_flight", "itinerary contains an unknown flight")
    if not years or not years.issubset(set(load_settings().catalog.years)):
        raise ApiError(404, "unknown_flight", "itinerary contains an unknown flight")
    flights_by_id = {
        flight_id: catalog.get(year).by_id.get(flight_id)
        for flight_id in flight_ids
        for year in years
        if flight_id.rsplit("-", 1)[1][:4] == str(year)
    }
    if any(flights_by_id.get(flight_id) is None for flight_id in flight_ids):
        raise ApiError(404, "unknown_flight", "itinerary contains an unknown flight")
    cat = Catalog(
        year=min(years),
        flights=[flights_by_id[flight_id] for flight_id in flight_ids],
    )
    legs = oracle.parse_itinerary_id(cat, itinerary_id)
    if legs is None:
        raise ApiError(404, "unknown_flight", "itinerary contains an unknown flight")
    if len(legs) > 2:
        raise ApiError(422, "invalid_itinerary", "at most one stop is allowed")

    reason = oracle.check_itinerary(
        cat,
        itinerary_id,
        legs[0].origin,
        legs[-1].destination,
        legs[0].origin_local_date,
        None,
    )
    if reason:
        raise ApiError(422, "invalid_itinerary", reason)
    return legs
