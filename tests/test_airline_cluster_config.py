import asyncio
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "airline" / "src"))

from flightcontrol import catalog, oracle
from airline.catalog_router import (  # noqa: E402
    build_itineraries_from_shard_rows,
    build_year_nodes,
    connection_search_years,
)
from airline.cluster_config import (  # noqa: E402
    evaluate_metric_expression,
    load_settings,
    memory_limited_node_count,
    selected_node_count,
)
from airline.scaling import NodeMetrics, ScalingPolicy  # noqa: E402
from airline import db as airline_db  # noqa: E402
from airline.api import common as airline_common  # noqa: E402
import importlib.util  # noqa: E402

_RECOVERY_DRILL_PATH = Path(__file__).resolve().parents[1] / "airline" / "scripts" / "recovery_drill.py"
_RECOVERY_DRILL_SPEC = importlib.util.spec_from_file_location("recovery_drill", _RECOVERY_DRILL_PATH)
assert _RECOVERY_DRILL_SPEC and _RECOVERY_DRILL_SPEC.loader
recovery_drill = importlib.util.module_from_spec(_RECOVERY_DRILL_SPEC)
_RECOVERY_DRILL_SPEC.loader.exec_module(recovery_drill)


def test_recovery_audit_snapshot_contains_live_activity_and_is_loss_baseline(monkeypatch):
    snapshots = iter([
        {"preflight-1", "preflight-2"},
        {"preflight-1", "preflight-2", "load-confirmed-1"},
    ])
    monkeypatch.setattr(recovery_drill, "confirmed_bookings", lambda _url: next(snapshots))
    baseline, observed = recovery_drill.capture_confirmed_audit_baseline(
        "http://test",
        preflight_ids={"preflight-1", "preflight-2"},
        require_live_load=True,
        activity_timeout=1,
    )
    assert baseline == {"preflight-1", "preflight-2", "load-confirmed-1"}
    assert observed == len(baseline)


def test_recovery_confirmed_id_endpoint_requires_consistent_snapshot(monkeypatch):
    calls = []

    def fake_get_json(url):
        calls.append(url)
        return {"count": 3, "booking_ids": ["b1", "b2", "b3"]}

    monkeypatch.setattr(recovery_drill, "get_json", fake_get_json)
    assert recovery_drill.confirmed_bookings("http://test") == {"b1", "b2", "b3"}
    assert calls == ["http://test/admin/cluster/confirmed-booking-ids"]


def test_recovery_confirmed_id_endpoint_rejects_mismatched_count(monkeypatch):
    monkeypatch.setattr(
        recovery_drill,
        "get_json",
        lambda _url: {"count": 4, "booking_ids": ["b1", "b2", "b3"]},
    )
    with pytest.raises(ValueError, match="inconsistent count"):
        recovery_drill.confirmed_bookings("http://test")




def test_recovery_lost_booking_ids_compares_full_confirmed_sets():
    before = {"old-1", "old-2", "created-during-load"}
    after = {"old-1", "old-2", "after-failover"}
    assert recovery_drill.missing_confirmed_ids(before, after) == ["created-during-load"]


def test_commit_latency_collector_counts_success_failure_and_reset():
    airline_common.commit_latency_snapshot(reset=True)
    airline_common.record_commit_latency(1.25)
    airline_common.record_commit_latency(2.75)
    airline_common.record_commit_latency(None)
    snapshot = airline_common.commit_latency_snapshot()
    assert snapshot == {
        "durations_ms": [1.25, 2.75],
        "attempts": 3,
        "failures": 1,
    }
    assert airline_common.commit_latency_snapshot(reset=True) == snapshot
    assert airline_common.commit_latency_snapshot() == {
        "durations_ms": [],
        "attempts": 0,
        "failures": 0,
    }


def test_sync_startup_fails_fast_if_standby_is_not_streaming(monkeypatch):
    calls = {"autocommit": 0, "execute": 0}

    class Connection:
        async def set_autocommit(self, _value):
            calls["autocommit"] += 1

        async def execute(self, _query):
            calls["execute"] += 1

        async def rollback(self):
            calls["rollback"] = calls.get("rollback", 0) + 1

    class ConnectionContext:
        async def __aenter__(self):
            return Connection()

        async def __aexit__(self, *_args):
            return False

    class Pool:
        def connection(self):
            return ConnectionContext()

    polls = {"replication": 0}

    async def fake_fetch_one(_conn, query, _params=()):
        polls["replication"] += 1
        if "pg_stat_replication" in query:
            return {"connected": False}
        raise AssertionError("startup must reject before altering replication settings")

    monkeypatch.setattr(airline_db, "fetch_one", fake_fetch_one)

    async def run_check():
        await airline_db.configure_replication(Pool(), "synchronous")

    with pytest.raises(RuntimeError, match="not a streaming replica"):
        asyncio.run(run_check())
    assert polls["replication"] == 1
    assert calls["autocommit"] == 0
    assert calls["execute"] == 0
    assert calls["rollback"] == 1


def test_sync_startup_waits_for_standby_to_reach_sync(monkeypatch):
    from types import SimpleNamespace

    class Connection:
        info = SimpleNamespace(transaction_status=SimpleNamespace(name="IDLE"))
        async def set_autocommit(self, _value):
            pass

        async def execute(self, _query):
            pass

        async def rollback(self):
            self.info.transaction_status.name = "IDLE"

    class ConnectionContext:
        async def __aenter__(self):
            return Connection()

        async def __aexit__(self, *_args):
            return False

    class Pool:
        def connection(self):
            return ConnectionContext()

    polls = {"replication": 0}

    async def fake_fetch_one(_conn, query, _params=()):
        if "pg_stat_replication" in query and "sync_state = 'sync'" not in query:
            polls["replication"] += 1
            return {"connected": True}
        if "pg_stat_replication" in query:
            polls["sync"] = polls.get("sync", 0) + 1
            return {"ready": polls["sync"] >= 2}
        if "pg_reload_conf" in query:
            return {"reloaded": True}
        if "pg_settings" in query:
            return {"setting": "FIRST 1 (booking_standby)"}
        raise AssertionError(f"unexpected query {query}")

    monkeypatch.setattr(airline_db, "fetch_one", fake_fetch_one)
    asyncio.run(airline_db.configure_replication(Pool(), "synchronous"))
    assert polls == {"replication": 1, "sync": 2}


def test_cluster_settings_and_ram_limit():
    settings = load_settings()
    assert settings.catalog.pool_slots == 8
    assert settings.catalog.node_memory_mib == 256
    assert memory_limited_node_count(8192, settings.catalog) == 8
    assert memory_limited_node_count(4352, settings.catalog) == 1


def test_comparison_modes_allow_one_or_two_catalog_nodes():
    settings = load_settings()
    one_node = settings.catalog.__class__(
        **{**settings.catalog.__dict__, "mode": "one_node"}
    )
    two_nodes = settings.catalog.__class__(
        **{**settings.catalog.__dict__, "mode": "two_nodes"}
    )
    assert selected_node_count(one_node) == 1
    assert selected_node_count(two_nodes) == 2


def test_metric_rules_allow_formulas_but_reject_code_execution():
    assert evaluate_metric_expression(
        "average_cpu >= 0.80 or maximum_ram >= 0.85",
        {"average_cpu": 0.7, "maximum_ram": 0.9},
    )
    assert evaluate_metric_expression(
        "average_cpu * active_nodes > 1.5",
        {"average_cpu": 0.5, "active_nodes": 4},
    )
    with pytest.raises(ValueError, match="unsupported"):
        evaluate_metric_expression("__import__('os').system('whoami')", {})


def test_scaling_rules_wait_for_configured_windows_and_cooldown():
    settings = load_settings()
    policy = ScalingPolicy(
        settings.scaling,
        minimum_nodes=2,
        minimum_flights_per_node=settings.catalog.minimum_flights_per_node,
    )
    busy = [
        NodeMetrics("catalog-1", 0.9, 0.5, 800),
        NodeMetrics("catalog-2", 0.9, 0.5, 800),
    ]
    assert policy.observe(busy, maximum_nodes=8, now=1.0, transaction_ms=2) is None
    assert policy.observe(busy, maximum_nodes=8, now=1.7, transaction_ms=2) is None
    assert policy.observe(busy, maximum_nodes=8, now=1.8, transaction_ms=2).direction == "up"
    quiet = [
        NodeMetrics("catalog-1", 0.2, 0.2, 800),
        NodeMetrics("catalog-2", 0.2, 0.2, 800),
        NodeMetrics("catalog-3", 0.2, 0.2, 800),
    ]
    assert policy.observe(quiet, maximum_nodes=8, now=2.0, transaction_ms=2) is None
    assert policy.observe(quiet, maximum_nodes=8, now=7.0, transaction_ms=2) is None
    assert policy.observe(quiet, maximum_nodes=8, now=8.5, transaction_ms=2).direction == "down"


@pytest.mark.parametrize(
    ("origin", "destination", "travel_day"),
    [
        ("BOI", "JFK", "2027-05-04"),
        ("SEA", "ATL", "2027-05-04"),
        ("LAX", "SFO", "2028-07-12"),
        ("BOS", "DEN", "2028-11-03"),
    ],
)
def test_time_shard_search_matches_the_existing_itinerary_oracle(
    origin, destination, travel_day
):
    from datetime import date

    day = date.fromisoformat(travel_day)
    full_catalog = catalog.get(day.year)
    first_legs = full_catalog.by_origin_date.get((origin, day), [])
    windows = {}
    for flight in first_legs:
        if flight.destination == destination:
            continue
        low = flight.arrival + oracle.MIN_LAYOVER
        high = flight.arrival + oracle.MAX_LAYOVER
        if flight.destination in windows:
            old_low, old_high = windows[flight.destination]
            windows[flight.destination] = (min(old_low, low), max(old_high, high))
        else:
            windows[flight.destination] = (low, high)
    connection_legs = [
        flight
        for airport, (low, high) in windows.items()
        for flight in full_catalog.by_origin.get(airport, [])
        if low <= flight.departure <= high and flight.destination == destination
    ]

    expected = oracle.itineraries(full_catalog, origin, destination, day)
    actual = build_itineraries_from_shard_rows(
        origin, destination, day, first_legs, connection_legs
    )
    assert [itinerary.itinerary_id for itinerary in actual] == [
        itinerary.itinerary_id for itinerary in expected
    ]


def test_catalog_years_are_split_and_replicated_for_extra_read_nodes():
    catalogs = [catalog.get(2027), catalog.get(2028)]
    year_nodes, counts = build_year_nodes(catalogs, ["catalog-1", "catalog-2"])
    assert year_nodes == {
        2027: ("catalog-1",),
        2028: ("catalog-2",),
    }
    assert set(counts) == {"catalog-1", "catalog-2"}
    assert min(counts.values()) >= 200

    replicated, replicated_counts = build_year_nodes(
        catalogs, ["catalog-1", "catalog-2", "catalog-3"]
    )
    assert {node for nodes in replicated.values() for node in nodes} == {
        "catalog-1",
        "catalog-2",
        "catalog-3",
    }
    assert replicated_counts["catalog-3"] >= 200


def test_connection_window_routes_both_years_when_crossing_local_new_year():
    from datetime import datetime, timezone

    years = connection_search_years(
        "JFK",
        (
            datetime(2028, 1, 1, 4, 30, tzinfo=timezone.utc),
            datetime(2028, 1, 1, 6, 30, tzinfo=timezone.utc),
        ),
    )
    assert years == (2027, 2028)
