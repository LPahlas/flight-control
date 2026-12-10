from __future__ import annotations

import asyncio
import os
import time
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

from psycopg.conninfo import make_conninfo
from psycopg import OperationalError
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool, PoolTimeout

from flightcontrol import oracle
from flightcontrol.catalog import AIRPORT_BY_CODE, Catalog, Flight

from .cluster_config import ClusterSettings
from .db import fetch_all, fetch_one, jsonb


_CATALOG_SCHEMA = Path(__file__).with_name("catalog_schema.sql")
_FLIGHT_COLUMNS = (
    "flight_id, flight_number, origin, destination, departure, arrival, "
    "origin_local_date, capacity, base_fare_cents, distance_mi"
)
_SEARCH_FIRST_LEG = """
    SELECT flight_id, flight_number, origin, destination, departure, arrival,
           origin_local_date, capacity, base_fare_cents, distance_mi
    FROM catalog_flights
    WHERE generation = %s AND origin = %s AND origin_local_date = %s
    ORDER BY departure, flight_id
"""
_SEARCH_CONNECTIONS = """
    SELECT flight_id, flight_number, origin, destination, departure, arrival,
           origin_local_date, capacity, base_fare_cents, distance_mi
    FROM catalog_flights
    WHERE generation = %s AND origin = %s
      AND departure >= %s AND departure <= %s AND destination = %s
    ORDER BY departure, flight_id
"""


@dataclass(frozen=True)
class CatalogSnapshot:
    generation: int
    active_nodes: tuple[str, ...]
    year_nodes: dict[int, tuple[str, ...]]
    flight_counts: dict[str, int]


def build_year_nodes(
    catalogs: list[Catalog],
    active_nodes: list[str],
) -> tuple[dict[int, tuple[str, ...]], dict[str, int]]:
    if not active_nodes:
        raise ValueError("at least one catalog node must be active")
    year_counts: dict[int, int] = {}
    for flight_catalog in catalogs:
        year_counts[flight_catalog.year] = (
            year_counts.get(flight_catalog.year, 0) + len(flight_catalog.flights)
        )
    if not year_counts:
        raise ValueError("catalogs contain no flights")

    ordered_nodes = sorted(active_nodes)
    years = sorted(year_counts)
    year_nodes: dict[int, list[str]] = {year: [] for year in years}
    loads = {node_id: 0 for node_id in ordered_nodes}

    if len(ordered_nodes) <= len(years):
        for year in years:
            owner = min(ordered_nodes, key=lambda node_id: (loads[node_id], node_id))
            year_nodes[year].append(owner)
            loads[owner] += year_counts[year]
    else:
        for year, node_id in zip(years, ordered_nodes):
            year_nodes[year].append(node_id)
            loads[node_id] += year_counts[year]
        for node_id in ordered_nodes[len(years):]:
            year = min(
                years,
                key=lambda value: (
                    len(year_nodes[value]),
                    -year_counts[value],
                    value,
                ),
            )
            year_nodes[year].append(node_id)
            loads[node_id] += year_counts[year]

    if any(load < 200 for load in loads.values()):
        raise ValueError("every active catalog node must store at least 200 flights")
    return (
        {year: tuple(node_ids) for year, node_ids in year_nodes.items()},
        loads,
    )


def connection_search_years(
    airport: str,
    bounds: tuple[datetime, datetime],
) -> tuple[int, ...]:
    zone = AIRPORT_BY_CODE[airport].zone
    first_year = bounds[0].astimezone(zone).year
    last_year = bounds[1].astimezone(zone).year
    return tuple(range(first_year, last_year + 1))


def build_itineraries_from_shard_rows(
    origin: str,
    destination: str,
    travel_day: date,
    first_legs: list[Flight],
    connection_legs: list[Flight],
) -> list[oracle.Itinerary]:
    subset = Catalog(year=travel_day.year, flights=first_legs + connection_legs)
    return oracle.itineraries(subset, origin, destination, travel_day)


class CatalogRouter:
    """Coordinates searches over PostgreSQL shards partitioned by flight year."""

    def __init__(
        self,
        booking_pool: AsyncConnectionPool,
        settings: ClusterSettings,
        catalogs: list[Catalog],
        *,
        hosts: list[str] | None = None,
    ) -> None:
        self.booking_pool = booking_pool
        self.settings = settings
        self.catalogs = catalogs
        self.hosts = hosts or [
            f"catalog-{slot}" for slot in range(1, settings.catalog.pool_slots + 1)
        ]
        if len(self.hosts) < settings.catalog.pool_slots:
            raise ValueError("CATALOG_NODE_HOSTS must name every configured pool slot")
        self._pools: dict[str, AsyncConnectionPool] = {}
        self._opened_nodes: set[str] = set()
        self._snapshot: CatalogSnapshot | None = None
        self._snapshot_lock = asyncio.Lock()
        self._rebalance_lock = asyncio.Lock()
        self._active_searches: dict[int, int] = {}
        self._replica_cursors: dict[int, int] = {}
        self._username = os.environ.get("AIRLINE_CATALOG_DB_USER", "airline")
        self._password = os.environ.get("AIRLINE_CATALOG_DB_PASSWORD", "airline")
        self._database = os.environ.get("AIRLINE_CATALOG_DB_NAME", "airline_catalog")
        self._port = os.environ.get("AIRLINE_CATALOG_DB_PORT", "5432")

    @property
    def snapshot(self) -> CatalogSnapshot:
        if self._snapshot is None:
            raise RuntimeError("catalog router has not been initialized")
        return self._snapshot

    async def open(self, configured_node_count: int) -> None:
        host_by_id = {
            f"catalog-{index}": host
            for index, host in enumerate(self.hosts, start=1)
        }
        active = [f"catalog-{index}" for index in range(1, configured_node_count + 1)]
        if configured_node_count > self.settings.catalog.pool_slots:
            raise ValueError("configured catalog node count exceeds the predeclared pool")
        for node_id in active:
            self._pools[node_id] = self._create_pool(host_by_id[node_id])
            await self._open_pool(self._pools[node_id], node_id)
            self._opened_nodes.add(node_id)
            await self._initialize_shard(self._pools[node_id])

        async with self.booking_pool.connection() as conn:
            await conn.set_autocommit(True)
            try:
                await conn.execute("SELECT pg_advisory_lock(4341)")
                topology = await fetch_one(
                    conn,
                    """
                    SELECT generation, active_nodes, year_nodes, flight_counts,
                           partition_key
                    FROM catalog_topology
                    WHERE singleton = TRUE
                    """,
                )
                if topology is None:
                    year_nodes, counts = build_year_nodes(self.catalogs, active)
                    await self._write_generation(1, active, year_nodes)
                    await conn.execute(
                        """
                        INSERT INTO catalog_topology (
                            singleton, generation, active_nodes, airport_owners,
                            year_nodes, flight_counts, partition_key, updated_at
                        )
                        VALUES (TRUE, 1, %s, '{}'::jsonb, %s, %s, 'year', clock_timestamp())
                        """,
                        (active, jsonb(year_nodes), jsonb(counts)),
                    )
                    self._snapshot = CatalogSnapshot(
                        1, tuple(active), year_nodes, counts
                    )
                    return

                saved_nodes = list(topology["active_nodes"])
                self._snapshot = CatalogSnapshot(
                    int(topology["generation"]),
                    tuple(saved_nodes),
                    {
                        int(year): tuple(node_ids)
                        for year, node_ids in dict(topology["year_nodes"]).items()
                    },
                    dict(topology["flight_counts"]),
                )
                configured_nodes = [
                    f"catalog-{index}"
                    for index in range(1, configured_node_count + 1)
                ]
                if (
                    topology["partition_key"] != "year"
                    or not topology["year_nodes"]
                    or tuple(configured_nodes) != self._snapshot.active_nodes
                ):
                    await self.rebalance(configured_nodes)
                else:
                    await self._verify_generation(self.snapshot)
            finally:
                await conn.execute("SELECT pg_advisory_unlock(4341)")
                await conn.set_autocommit(False)

    async def _open_pool(self, pool: AsyncConnectionPool, node_id: str) -> None:
        await pool.open(wait=False)
        deadline = asyncio.get_running_loop().time() + 60
        while True:
            try:
                async with pool.connection(timeout=1) as conn:
                    await conn.execute("SELECT 1")
                return
            except (OperationalError, PoolTimeout) as exc:
                if asyncio.get_running_loop().time() >= deadline:
                    raise RuntimeError(
                        f"catalog node {node_id} did not become ready within 60 seconds"
                    ) from exc
                await asyncio.sleep(0.5)

    def _create_pool(self, host: str) -> AsyncConnectionPool:
        return AsyncConnectionPool(
            conninfo=make_conninfo(
                host=host,
                port=self._port,
                dbname=self._database,
                user=self._username,
                password=self._password,
            ),
            min_size=1,
            max_size=16,
            timeout=1.5,
            kwargs={"row_factory": dict_row},
            open=False,
        )

    async def _initialize_shard(self, pool: AsyncConnectionPool) -> None:
        schema = _CATALOG_SCHEMA.read_text(encoding="utf-8")
        async with pool.connection() as conn:
            for statement in schema.split(";"):
                if statement.strip():
                    await conn.execute(statement)

    async def seed_initial_generation(self) -> None:
        if self._snapshot is None:
            raise RuntimeError("catalog router has not been initialized")
        async with self.booking_pool.connection() as conn:
            existing = await fetch_one(
                conn,
                "SELECT COUNT(*) AS count FROM catalog_topology WHERE singleton = TRUE",
            )
        if existing is None:
            raise RuntimeError("catalog topology was not initialized")
        await self._verify_generation(self.snapshot)

    async def _write_generation(
        self,
        generation: int,
        active_nodes: list[str],
        year_nodes: dict[int, tuple[str, ...]],
    ) -> None:
        flights_by_node: dict[str, list[Flight]] = {
            node_id: [] for node_id in active_nodes
        }
        for flight_catalog in self.catalogs:
            owners = year_nodes.get(flight_catalog.year, ())
            if not owners:
                raise ValueError(
                    f"no catalog node is assigned year {flight_catalog.year}"
                )
            for node_id in owners:
                flights_by_node[node_id].extend(flight_catalog.flights)

        for node_id, flights in flights_by_node.items():
            if len(flights) < self.settings.catalog.minimum_flights_per_node:
                raise ValueError(
                    f"{node_id} would own {len(flights)} flights; "
                    f"minimum is {self.settings.catalog.minimum_flights_per_node}"
                )
            async with self._pools[node_id].connection() as conn:
                async with conn.transaction():
                    await conn.execute(
                        "DELETE FROM catalog_flights WHERE generation = %s",
                        (generation,),
                    )
                    async with conn.cursor() as cur:
                        async with cur.copy(
                            f"""
                            COPY catalog_flights (
                                generation, {_FLIGHT_COLUMNS}
                            ) FROM STDIN
                            """
                        ) as copy:
                            for flight in flights:
                                await copy.write_row(
                                    (
                                        generation,
                                        flight.flight_id,
                                        flight.flight_number,
                                        flight.origin,
                                        flight.destination,
                                        flight.departure,
                                        flight.arrival,
                                        flight.origin_local_date,
                                        flight.capacity,
                                        flight.base_fare_cents,
                                        flight.distance_mi,
                                    )
                                )
                    await conn.execute("ANALYZE catalog_flights")

    async def _verify_generation(self, snapshot: CatalogSnapshot) -> None:
        for node_id in snapshot.active_nodes:
            expected = snapshot.flight_counts[node_id]
            async with self._pools[node_id].connection() as conn:
                rows = await fetch_all(
                    conn,
                    """
                    SELECT EXTRACT(YEAR FROM origin_local_date)::integer AS year,
                           COUNT(*)::integer AS count
                    FROM catalog_flights
                    WHERE generation = %s
                    GROUP BY year
                    ORDER BY year
                    """,
                    (snapshot.generation,),
                )
            actual_by_year = {
                int(row["year"]): int(row["count"])
                for row in rows
            }
            expected_by_year: dict[int, int] = {}
            for flight_catalog in self.catalogs:
                year = flight_catalog.year
                if node_id in snapshot.year_nodes.get(year, ()):
                    expected_by_year[year] = (
                        expected_by_year.get(year, 0)
                        + len(flight_catalog.flights)
                    )
            actual = sum(actual_by_year.values())
            if actual != expected or actual_by_year != expected_by_year:
                raise RuntimeError(
                    f"{node_id} catalog generation {snapshot.generation} has "
                    f"{actual} rows across years {actual_by_year}; expected "
                    f"{expected} rows across years {expected_by_year}"
                )

    async def itineraries(
        self,
        origin: str,
        destination: str,
        travel_day: date,
    ) -> tuple[list[oracle.Itinerary], float]:
        snapshot = await self._acquire_snapshot()
        try:
            return await self._search(snapshot, origin, destination, travel_day)
        finally:
            await self._release_snapshot(snapshot.generation)

    async def _search(
        self,
        snapshot: CatalogSnapshot,
        origin: str,
        destination: str,
        travel_day: date,
    ) -> tuple[list[oracle.Itinerary], float]:
        started = time.perf_counter()
        if travel_day.year not in snapshot.year_nodes:
            return [], (time.perf_counter() - started) * 1000
        year_owner = self._select_year_node(snapshot, travel_day.year)
        async with self._pools[year_owner].connection() as conn:
            first_rows = await fetch_all(
                conn,
                _SEARCH_FIRST_LEG,
                (snapshot.generation, origin, travel_day),
            )
        first_legs = [_flight_from_row(row) for row in first_rows]
        transfer_windows: dict[str, tuple[datetime, datetime]] = {}
        for flight in first_legs:
            if flight.destination == destination:
                continue
            low = flight.arrival + oracle.MIN_LAYOVER
            high = flight.arrival + oracle.MAX_LAYOVER
            previous = transfer_windows.get(flight.destination)
            if previous is None:
                transfer_windows[flight.destination] = (low, high)
            else:
                transfer_windows[flight.destination] = (
                    min(previous[0], low),
                    max(previous[1], high),
                )

        async def connection_flights(
            airport: str, bounds: tuple[datetime, datetime]
        ) -> list[Flight]:
            owners = {
                self._select_year_node(snapshot, year)
                for year in connection_search_years(airport, bounds)
                if year in snapshot.year_nodes
            }

            async def query_owner(owner: str) -> list[dict[str, Any]]:
                async with self._pools[owner].connection() as conn:
                    return await fetch_all(
                        conn,
                        _SEARCH_CONNECTIONS,
                        (
                            snapshot.generation,
                            airport,
                            bounds[0],
                            bounds[1],
                            destination,
                        ),
                    )

            groups = await asyncio.gather(
                *(query_owner(owner) for owner in sorted(owners))
            )
            return [
                _flight_from_row(row)
                for group in groups
                for row in group
            ]

        connection_groups = await asyncio.gather(
            *(
                connection_flights(airport, bounds)
                for airport, bounds in transfer_windows.items()
            )
        )
        connection_legs = [
            flight for group in connection_groups for flight in group
        ]
        found = build_itineraries_from_shard_rows(
            origin,
            destination,
            travel_day,
            first_legs,
            connection_legs,
        )
        return found, (time.perf_counter() - started) * 1000

    async def _acquire_snapshot(self) -> CatalogSnapshot:
        async with self._snapshot_lock:
            snapshot = self.snapshot
            self._active_searches[snapshot.generation] = (
                self._active_searches.get(snapshot.generation, 0) + 1
            )
            return snapshot

    async def _release_snapshot(self, generation: int) -> None:
        async with self._snapshot_lock:
            active = self._active_searches[generation] - 1
            if active:
                self._active_searches[generation] = active
            else:
                del self._active_searches[generation]

    async def _wait_for_generation_idle(self, generation: int) -> None:
        while True:
            async with self._snapshot_lock:
                if self._active_searches.get(generation, 0) == 0:
                    return
            await asyncio.sleep(0.01)

    async def _delete_old_generations(self, node_ids: set[str], generation: int) -> None:
        for node_id in node_ids:
            pool = self._pools.get(node_id)
            if pool is None or node_id not in self._opened_nodes:
                continue
            async with pool.connection() as conn:
                await conn.execute(
                    "DELETE FROM catalog_flights WHERE generation < %s",
                    (generation,),
                )

    async def explain_search(
        self,
        origin: str,
        destination: str,
        travel_day: date,
    ) -> dict[str, Any]:
        snapshot = await self._acquire_snapshot()
        try:
            owner = self._select_year_node(snapshot, travel_day.year)
            async with self._pools[owner].connection() as conn:
                rows = await fetch_all(
                    conn,
                    "EXPLAIN (ANALYZE, BUFFERS, FORMAT TEXT) " + _SEARCH_FIRST_LEG,
                    (snapshot.generation, origin, travel_day),
                )
            itineraries, elapsed_ms = await self._search(
                snapshot, origin, destination, travel_day
            )
            return {
                "node_id": owner,
                "year_nodes": snapshot.year_nodes,
                "generation": snapshot.generation,
                "active_nodes": list(snapshot.active_nodes),
                "plan": [row["QUERY PLAN"] for row in rows],
                "itinerary_count": len(itineraries),
                "catalog_search_ms": elapsed_ms,
            }
        finally:
            await self._release_snapshot(snapshot.generation)

    async def rebalance(self, active_nodes: list[str]) -> dict[str, Any]:
        async with self._rebalance_lock:
            return await self._rebalance(active_nodes)

    async def _rebalance(self, active_nodes: list[str]) -> dict[str, Any]:
        if not active_nodes or len(set(active_nodes)) != len(active_nodes):
            raise ValueError("active node list must be non-empty and contain no duplicates")
        if len(active_nodes) > self.settings.catalog.pool_slots:
            raise ValueError("requested node count exceeds the predeclared pool")
        old_snapshot = self.snapshot
        for node_id in active_nodes:
            if node_id not in self._pools:
                slot = _node_slot(node_id, len(self.hosts))
                self._pools[node_id] = self._create_pool(self.hosts[slot - 1])
            if node_id not in self._opened_nodes:
                await self._open_pool(self._pools[node_id], node_id)
                self._opened_nodes.add(node_id)
                await self._initialize_shard(self._pools[node_id])

        year_nodes, counts = build_year_nodes(self.catalogs, active_nodes)
        generation = old_snapshot.generation + 1
        await self._write_generation(generation, active_nodes, year_nodes)
        new_snapshot = CatalogSnapshot(
            generation, tuple(active_nodes), year_nodes, counts
        )
        await self._verify_generation(new_snapshot)
        started = time.perf_counter()
        async with self.booking_pool.connection() as conn:
            async with conn.transaction():
                await conn.execute(
                    """
                    UPDATE catalog_topology
                    SET generation = %s,
                        active_nodes = %s,
                        year_nodes = %s,
                        flight_counts = %s,
                        partition_key = 'year',
                        updated_at = clock_timestamp()
                    WHERE singleton = TRUE
                    """,
                    (generation, active_nodes, jsonb(year_nodes), jsonb(counts)),
                )
        cutover_ms = (time.perf_counter() - started) * 1000
        async with self._snapshot_lock:
            self._snapshot = new_snapshot
        await self._wait_for_generation_idle(old_snapshot.generation)
        await self._delete_old_generations(
            set(old_snapshot.active_nodes) | set(active_nodes),
            generation,
        )
        for node_id in set(old_snapshot.active_nodes).difference(active_nodes):
            pool = self._pools.pop(node_id, None)
            if pool is not None:
                await pool.close()
            self._opened_nodes.discard(node_id)
        return {
            "generation": generation,
            "active_nodes": active_nodes,
            "year_nodes": year_nodes,
            "flight_counts": counts,
            "routing_cutover_ms": cutover_ms,
            "routing_cutover_budget_ms": (
                self.settings.scaling.cutover_budget_per_node_ms * len(active_nodes)
            ),
        }

    def _select_year_node(
        self,
        snapshot: CatalogSnapshot,
        year: int,
    ) -> str:
        nodes = snapshot.year_nodes.get(year)
        if not nodes:
            raise ValueError(f"no catalog node owns year {year}")
        cursor = self._replica_cursors.get(year, 0)
        self._replica_cursors[year] = cursor + 1
        return nodes[cursor % len(nodes)]

    async def close(self) -> None:
        await asyncio.gather(*(pool.close() for pool in self._pools.values()))
        self._opened_nodes.clear()


def _flight_from_row(row: dict[str, Any]) -> Flight:
    return Flight(
        flight_id=row["flight_id"],
        flight_number=row["flight_number"],
        origin=row["origin"],
        destination=row["destination"],
        departure=row["departure"],
        arrival=row["arrival"],
        origin_local_date=row["origin_local_date"],
        capacity=int(row["capacity"]),
        base_fare_cents=int(row["base_fare_cents"]),
        distance_mi=int(row["distance_mi"]),
    )


def _node_slot(node_id: str, pool_slots: int) -> int:
    try:
        slot = int(node_id.rsplit("-", 1)[1])
    except (IndexError, ValueError) as exc:
        raise ValueError(f"invalid catalog node identifier: {node_id}") from exc
    if not 1 <= slot <= pool_slots:
        raise ValueError(f"catalog node {node_id!r} is outside the configured pool")
    return slot
