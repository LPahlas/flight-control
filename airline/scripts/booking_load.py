from __future__ import annotations

import argparse
import json
import statistics
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


ROUTES = (
    ("BOI", "JFK", "2027-05-04"),
    ("SEA", "ATL", "2027-05-04"),
    ("LAX", "SFO", "2027-07-12"),
    ("BOS", "DEN", "2027-11-03"),
    ("BOI", "JFK", "2028-05-04"),
    ("SEA", "ATL", "2028-05-04"),
    ("LAX", "SFO", "2028-07-12"),
    ("BOS", "DEN", "2028-11-03"),
)


def get_json(url: str) -> tuple[int, dict]:
    try:
        with urlopen(url, timeout=5) as response:
            return response.status, json.loads(response.read())
    except HTTPError as exc:
        try:
            body = json.loads(exc.read())
        except json.JSONDecodeError:
            body = {}
        return exc.code, body


def post_json(
    url: str, payload: dict
) -> tuple[int, dict, float | None, float | None]:
    request = Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=5) as response:
            timing = response.headers.get("Server-Timing")
            server_ms = _server_timing_ms(timing, "app")
            commit_ms = _server_timing_ms(timing, "commit")
            return response.status, json.loads(response.read()), server_ms, commit_ms
    except HTTPError as exc:
        try:
            body = json.loads(exc.read())
        except json.JSONDecodeError:
            body = {}
        timing = exc.headers.get("Server-Timing")
        server_ms = _server_timing_ms(timing, "app")
        commit_ms = _server_timing_ms(timing, "commit")
        return exc.code, body, server_ms, commit_ms


def _server_timing_ms(value: str | None, metric_name: str) -> float | None:
    if not value:
        return None
    for metric in value.split(","):
        if metric.strip().startswith(f"{metric_name};dur="):
            try:
                return float(metric.strip().split("=", 1)[1])
            except ValueError:
                return None
    return None


def percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    position = (len(ordered) - 1) * fraction
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    weight = position - low
    return ordered[low] * (1 - weight) + ordered[high] * weight


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate traveler-like search, hold, and booking traffic."
    )
    parser.add_argument("--url", default="http://127.0.0.1:8080")
    parser.add_argument("--duration", type=int, default=180)
    parser.add_argument("--workers", type=int, default=32)
    parser.add_argument("--output", default=None)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.duration < 1 or args.workers < 1:
        raise ValueError("duration and workers must be positive")
    stop_at = time.monotonic() + args.duration
    stopped = threading.Event()
    counts = {
        "searches": 0,
        "holds": 0,
        "bookings": 0,
        "rejections": 0,
        "errors": 0,
    }
    booking_server_ms: list[float] = []
    booking_commit_ms: list[float] = []
    write_commit_ms: list[float] = []
    booking_round_trip_ms: list[float] = []
    search_statuses: dict[str, int] = {}
    hold_statuses: dict[str, int] = {}
    booking_statuses: dict[str, int] = {}
    error_types: dict[str, int] = {}
    lock = threading.Lock()
    base_url = args.url.rstrip("/")
    commit_latency_available = False
    try:
        with urlopen(f"{base_url}/admin/cluster/commit-metrics?reset=true", timeout=5) as response:
            commit_latency_available = response.status == 200
    except (OSError, ValueError):
        pass

    def increment(key: str) -> None:
        with lock:
            counts[key] += 1

    def record_status(target: dict[str, int], status: int | None) -> None:
        key = str(status) if status is not None else "no response"
        with lock:
            target[key] = target.get(key, 0) + 1

    def record_error(exc: Exception) -> None:
        with lock:
            name = type(exc).__name__
            error_types[name] = error_types.get(name, 0) + 1

    def record_booking(
        server_ms: float | None, commit_ms: float | None, round_trip_ms: float
    ) -> None:
        with lock:
            if server_ms is not None:
                booking_server_ms.append(server_ms)
            if commit_ms is not None:
                booking_commit_ms.append(commit_ms)
            booking_round_trip_ms.append(round_trip_ms)

    def worker(worker_id: int) -> None:
        route_index = worker_id % len(ROUTES)
        while time.monotonic() < stop_at and not stopped.is_set():
            origin, destination, travel_day = ROUTES[route_index]
            route_index = (route_index + 1) % len(ROUTES)
            query = urlencode(
                {
                    "origin": origin,
                    "destination": destination,
                    "date": travel_day,
                    "passengers": 1,
                }
            )
            try:
                status, search = get_json(f"{base_url}/search?{query}")
                increment("searches")
                record_status(search_statuses, status)
                if status != 200:
                    increment("errors")
                    continue
                options = search.get("itineraries", [])
                if not options:
                    continue
                status, hold, _, _ = post_json(
                    f"{base_url}/holds",
                    {"itinerary_id": options[0]["itinerary_id"], "passengers": 1},
                )
                record_status(hold_statuses, status)
                if status != 201:
                    increment("rejections" if status == 409 else "errors")
                    continue
                hold_commit = hold.get("commit_latency_ms")
                if hold_commit is not None:
                    with lock:
                        write_commit_ms.append(float(hold_commit))
                increment("holds")
                booking_started = time.perf_counter()
                status, booking_body, booking_server, booking_commit = post_json(
                    f"{base_url}/bookings",
                    {
                        "hold_id": hold["hold_id"],
                        "passengers": [{"name": f"Load Traveler {worker_id}"}],
                        "payment_token": "tok_ok_load",
                        "idempotency_key": f"load-{uuid.uuid4().hex}",
                    },
                )
                booking_round_trip = (time.perf_counter() - booking_started) * 1000
                if booking_commit is None and isinstance(booking_body, dict):
                    raw_commit_ms = booking_body.get("commit_latency_ms")
                    if raw_commit_ms is not None:
                        booking_commit = float(raw_commit_ms)
                record_booking(booking_server, booking_commit, booking_round_trip)
                record_status(booking_statuses, status)
                if booking_commit is not None:
                    with lock:
                        write_commit_ms.append(booking_commit)
                if status not in {200, 201}:
                    increment("rejections" if status == 410 else "errors")
                    continue
                increment("bookings")
            except (OSError, ValueError, KeyError) as exc:
                increment("errors")
                record_error(exc)
                time.sleep(0.1)

    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        try:
            futures = [
                executor.submit(worker, worker_id)
                for worker_id in range(args.workers)
            ]
            for future in futures:
                future.result()
        except KeyboardInterrupt:
            stopped.set()
            raise
    commit_metrics: dict = {"count": 0, "average_ms": 0, "median_ms": 0, "p95_ms": 0}
    if commit_latency_available:
        try:
            with urlopen(f"{base_url}/admin/cluster/commit-metrics", timeout=5) as response:
                commit_metrics = json.loads(response.read())
        except (OSError, ValueError, json.JSONDecodeError):
            commit_metrics["unavailable"] = True

    summary = {
        **counts,
        "workers": args.workers,
        "search_statuses": search_statuses,
        "hold_statuses": hold_statuses,
        "booking_statuses": booking_statuses,
        "error_types": error_types,
        "commit_metric_endpoint": commit_metrics,
        "duration_seconds": args.duration,
        "booking_commit_latency_ms": {
            "count": len(booking_commit_ms),
            "average": round(statistics.mean(booking_commit_ms), 3)
            if booking_commit_ms
            else 0,
            "median": round(percentile(booking_commit_ms, 0.5), 3),
            "p95": round(percentile(booking_commit_ms, 0.95), 3),
            "iqr": round(
                percentile(booking_commit_ms, 0.75)
                - percentile(booking_commit_ms, 0.25),
                3,
            ),
        },
        "all_write_commit_latency_ms": {
            "count": len(write_commit_ms),
            "average": round(statistics.mean(write_commit_ms), 3)
            if write_commit_ms
            else 0,
            "median": round(percentile(write_commit_ms, 0.5), 3),
            "p95": round(percentile(write_commit_ms, 0.95), 3),
            "iqr": round(
                percentile(write_commit_ms, 0.75)
                - percentile(write_commit_ms, 0.25),
                3,
            ),
        },
        "booking_server_timing_ms": {
            "count": len(booking_server_ms),
            "average": round(statistics.mean(booking_server_ms), 3)
            if booking_server_ms
            else 0,
            "median": round(percentile(booking_server_ms, 0.5), 3),
            "p95": round(percentile(booking_server_ms, 0.95), 3),
            "iqr": round(
                percentile(booking_server_ms, 0.75)
                - percentile(booking_server_ms, 0.25),
                3,
            ),
        },
        "booking_round_trip_ms": {
            "count": len(booking_round_trip_ms),
            "average": round(statistics.mean(booking_round_trip_ms), 3)
            if booking_round_trip_ms
            else 0,
            "median": round(percentile(booking_round_trip_ms, 0.5), 3),
            "p95": round(percentile(booking_round_trip_ms, 0.95), 3),
            "iqr": round(
                percentile(booking_round_trip_ms, 0.75)
                - percentile(booking_round_trip_ms, 0.25),
                3,
            ),
        },
    }
    if args.output:
        output_path = Path(args.output).resolve()
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
        summary["output_file"] = str(output_path)
    print(json.dumps(summary, indent=2))
    return 0 if counts["errors"] == 0 else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, ValueError) as exc:
        print(f"booking load failed: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
