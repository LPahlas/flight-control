from __future__ import annotations

import asyncio
import os
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import timezone
from pathlib import Path

from psycopg import AsyncConnection
from psycopg.conninfo import make_conninfo
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from flightcontrol import catalog

from .cluster_config import load_settings

DATABASE_URL = os.environ.get("DATABASE_URL")
POOL_MIN_SIZE = int(os.environ.get("AIRLINE_DB_POOL_MIN", "4"))
POOL_MAX_SIZE = int(os.environ.get("AIRLINE_DB_POOL_MAX", "32"))
POOL_MAX_WAITING = int(os.environ.get("AIRLINE_DB_MAX_WAITING", "128"))
_CONNECTION_OPTIONS = (
    "-c lock_timeout=1200ms "
    "-c statement_timeout=1800ms "
    "-c idle_in_transaction_session_timeout=5s "
    "-c synchronous_commit=on"
)
SCHEMA_PATH = Path(__file__).with_name("schema.sql")
_SYNCHRONOUS_STANDBY_NAMES = "FIRST 1 (booking_standby)"


def create_pool() -> AsyncConnectionPool:
    return AsyncConnectionPool(
        conninfo=DATABASE_URL
        or make_conninfo(
            host=os.environ.get("AIRLINE_DB_HOST", "localhost"),
            port=os.environ.get("AIRLINE_DB_PORT", "5432"),
            dbname=os.environ.get("AIRLINE_DB_NAME", "airline"),
            user=os.environ.get("AIRLINE_DB_USER", "airline"),
            password=os.environ.get("AIRLINE_DB_PASSWORD", "airline"),
        ),
        min_size=POOL_MIN_SIZE,
        max_size=POOL_MAX_SIZE,
        max_waiting=POOL_MAX_WAITING,
        timeout=1.5,
        kwargs={"row_factory": dict_row, "options": _CONNECTION_OPTIONS},
        open=False,
    )


async def initialize_database(pool: AsyncConnectionPool) -> None:
    schema = SCHEMA_PATH.read_text(encoding="utf-8")
    async with pool.connection() as conn:
        for statement in schema.split(";"):
            if statement.strip():
                await conn.execute(statement)

    await seed_catalog(pool)


async def configure_replication(
    pool: AsyncConnectionPool,
    mode: str,
) -> None:
    if mode not in {"synchronous", "asynchronous"}:
        raise ValueError(f"unsupported replication mode: {mode}")
    standby_names = _SYNCHRONOUS_STANDBY_NAMES if mode == "synchronous" else ""
    async with pool.connection() as conn:
        if mode == "synchronous":
            # A promoted cluster has no connected WAL receiver on the original
            # primary. Reject it before ALTER SYSTEM or any startup writes.
            row = await fetch_one(
                conn,
                """
                SELECT EXISTS (
                    SELECT 1 FROM pg_stat_replication
                    WHERE application_name = 'booking_standby'
                      AND state = 'streaming'
                ) AS connected
                """,
            )
            if not row or not row["connected"]:
                await conn.rollback()
                raise RuntimeError(
                    "Cannot start in synchronous mode: booking_standby is not a "
                    "streaming replica. The standby volume may already be promoted; "
                    "use a fresh, unique Compose project and volume for this trial."
                )
            await conn.rollback()

        # Configure without synchronous commit waits, then wait until PostgreSQL
        # reports the designated standby as synchronous. Startup DDL must not be
        # allowed to block waiting on a standby that has not reached sync state.
        await conn.set_autocommit(True)
        try:
            await conn.execute(
                sql.SQL("ALTER SYSTEM SET synchronous_standby_names = {}").format(
                    sql.Literal(standby_names)
                )
            )
            row = await fetch_one(conn, "SELECT pg_reload_conf() AS reloaded")
            if not row or not row["reloaded"]:
                raise RuntimeError("PostgreSQL did not reload replication settings")

            deadline = asyncio.get_running_loop().time() + 5
            while True:
                row = await fetch_one(
                    conn,
                    "SELECT setting FROM pg_settings "
                    "WHERE name = 'synchronous_standby_names'",
                )
                if row and row["setting"] == standby_names:
                    break
                if asyncio.get_running_loop().time() >= deadline:
                    current = row["setting"] if row else "<missing>"
                    raise RuntimeError(
                        "PostgreSQL synchronous_standby_names did not apply "
                        f"configured value {standby_names!r} (current: {current!r})"
                    )
                await asyncio.sleep(0.1)

            if mode == "synchronous":
                sync_deadline = asyncio.get_running_loop().time() + 20
                while True:
                    row = await fetch_one(
                        conn,
                        """
                        SELECT EXISTS (
                            SELECT 1 FROM pg_stat_replication
                            WHERE application_name = 'booking_standby'
                              AND state = 'streaming'
                              AND sync_state = 'sync'
                        ) AS ready
                        """,
                    )
                    if row and row["ready"]:
                        break
                    if asyncio.get_running_loop().time() >= sync_deadline:
                        raise RuntimeError(
                            "booking_standby connected but did not enter sync state "
                            "within 20 seconds; refusing to start writes"
                        )
                    await conn.rollback()
                    await asyncio.sleep(0.1)
        finally:
            if conn.info.transaction_status.name != "IDLE":
                await conn.rollback()
            await conn.set_autocommit(False)


@asynccontextmanager
async def measured_transaction(
    conn: AsyncConnection,
    record_commit: Callable[[float | None], None] | None = None,
) -> AsyncIterator[None]:
    """Commit a transaction and optionally record its successful commit wait."""
    transaction = conn.transaction()
    await transaction.__aenter__()
    try:
        yield
    except BaseException as exc:
        await transaction.__aexit__(type(exc), exc, exc.__traceback__)
        raise
    else:
        commit_started = time.perf_counter()
        try:
            await transaction.__aexit__(None, None, None)
        except BaseException:
            if record_commit is not None:
                record_commit(None)
            raise
        else:
            if record_commit is not None:
                record_commit((time.perf_counter() - commit_started) * 1000)


async def seed_catalog(pool: AsyncConnectionPool) -> None:
    """Seed once under a transaction-scoped lock; a failed COPY rolls back fully."""
    years = load_settings().catalog.years
    catalogs = [catalog.get(year) for year in years]
    expected_count = sum(len(cat.flights) for cat in catalogs)
    async with pool.connection() as conn:
        async with conn.transaction():
            await conn.execute("SELECT pg_advisory_xact_lock(4340)")
            await conn.execute("SET LOCAL statement_timeout = 0")
            await conn.execute(
                """
                CREATE TEMPORARY TABLE flight_catalog_seed
                (LIKE flights INCLUDING DEFAULTS)
                ON COMMIT DROP
                """
            )
            async with conn.cursor() as cur:
                async with cur.copy(
                    """
                    COPY flight_catalog_seed (
                        flight_id, flight_number, origin, destination, departure, arrival,
                        origin_local_date, capacity, base_fare_cents, distance_mi
                    ) FROM STDIN
                    """
                ) as copy:
                    for flight_catalog in catalogs:
                        for flight in flight_catalog.flights:
                            await copy.write_row(
                                (
                                    flight.flight_id,
                                    flight.flight_number,
                                    flight.origin,
                                    flight.destination,
                                    flight.departure.astimezone(timezone.utc),
                                    flight.arrival.astimezone(timezone.utc),
                                    flight.origin_local_date,
                                    flight.capacity,
                                    flight.base_fare_cents,
                                    flight.distance_mi,
                                )
                            )
            await conn.execute(
                """
                INSERT INTO flights (
                    flight_id, flight_number, origin, destination, departure, arrival,
                    origin_local_date, capacity, base_fare_cents, distance_mi
                )
                SELECT flight_id, flight_number, origin, destination, departure, arrival,
                       origin_local_date, capacity, base_fare_cents, distance_mi
                FROM flight_catalog_seed
                ON CONFLICT (flight_id) DO NOTHING
                """
            )
            row = await fetch_one(conn, "SELECT COUNT(*) AS count FROM flights")
            if int(row["count"]) != expected_count:
                raise RuntimeError(
                    f"flight inventory has {row['count']} rows; expected {expected_count}"
                )


async def fetch_all(conn: AsyncConnection, query: str, params: tuple = ()) -> list[dict]:
    cur = await conn.execute(query, params)
    return await cur.fetchall()


async def fetch_one(conn: AsyncConnection, query: str, params: tuple = ()) -> dict | None:
    cur = await conn.execute(query, params)
    return await cur.fetchone()


def jsonb(value: object) -> Jsonb:
    return Jsonb(value)
