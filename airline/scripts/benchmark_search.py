from __future__ import annotations

import argparse
import csv
import json
import random
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


ROOT = Path(__file__).resolve().parents[2]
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


def percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    position = (len(ordered) - 1) * fraction
    low = int(position)
    high = min(low + 1, len(ordered) - 1)
    weight = position - low
    return ordered[low] * (1 - weight) + ordered[high] * weight


def parse_server_timing(value: str | None) -> dict[str, float]:
    timings: dict[str, float] = {}
    if not value:
        return timings
    for metric in value.split(","):
        name, *parameters = metric.strip().split(";")
        for parameter in parameters:
            key, separator, raw_value = parameter.strip().partition("=")
            if key == "dur" and separator:
                try:
                    timings[name] = float(raw_value)
                except ValueError:
                    continue
    return timings


def fetch_search(api_url: str, index: int, route: tuple[str, str, str]) -> dict:
    origin, destination, travel_day = route
    query = urlencode(
        {
            "origin": origin,
            "destination": destination,
            "date": travel_day,
            "passengers": 1,
        }
    )
    started = time.perf_counter()
    status = 200
    body = b""
    server_timings: dict[str, float] = {}
    try:
        with urlopen(f"{api_url}/search?{query}", timeout=10) as response:
            status = response.status
            body = response.read()
            server_timings = parse_server_timing(
                response.headers.get("Server-Timing")
            )
    except HTTPError as exc:
        status = exc.code
        body = exc.read()
        server_timings = parse_server_timing(exc.headers.get("Server-Timing"))
    elapsed_ms = (time.perf_counter() - started) * 1000
    try:
        payload = json.loads(body)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"search request {index} did not return JSON") from exc
    return {
        "request": index,
        "origin": origin,
        "destination": destination,
        "date": travel_day,
        "status": status,
        "response_ms": round(elapsed_ms, 3),
        "app_ms": round(server_timings["app"], 3)
        if "app" in server_timings
        else None,
        "catalog_ms": round(server_timings["catalog"], 3)
        if "catalog" in server_timings
        else None,
        "availability_ms": round(server_timings["availability"], 3)
        if "availability" in server_timings
        else None,
        "itinerary_count": len(payload.get("itineraries", [])),
    }


def run_requests(
    api_url: str,
    routes: list[tuple[str, str, str]],
    workers: int,
) -> tuple[list[dict], float]:
    started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=workers) as executor:
        results = list(
            executor.map(
                lambda item: fetch_search(api_url, item[0], item[1]),
                enumerate(routes, start=1),
            )
        )
    return results, time.perf_counter() - started


def timing_summary(results: list[dict], field: str) -> dict[str, float | int]:
    values = [
        float(result[field])
        for result in results
        if result.get(field) is not None
    ]
    if not values:
        return {
            "count": 0,
            "average_ms": 0,
            "median_ms": 0,
            "p95_ms": 0,
            "iqr_ms": 0,
        }
    return {
        "count": len(values),
        "average_ms": round(statistics.mean(values), 3),
        "median_ms": round(percentile(values, 0.5), 3),
        "p95_ms": round(percentile(values, 0.95), 3),
        "iqr_ms": round(percentile(values, 0.75) - percentile(values, 0.25), 3),
    }


def summarize_run(results: list[dict], elapsed_seconds: float) -> dict:
    response = timing_summary(results, "response_ms")
    return {
        "requests": len(results),
        "successful_responses": sum(result["status"] == 200 for result in results),
        "elapsed_seconds": round(elapsed_seconds, 3),
        "requests_per_second": round(len(results) / elapsed_seconds, 3),
        **{
            key: response[key]
            for key in ("average_ms", "median_ms", "p95_ms", "iqr_ms")
        },
        "components": {
            field: timing_summary(results, field)
            for field in ("app_ms", "catalog_ms", "availability_ms")
        },
    }


def write_results_csv(path: Path, results: list[dict], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=fields)
        writer.writeheader()
        writer.writerows(results)


def set_active_nodes(api_url: str, node_count: int) -> dict:
    endpoint = f"{api_url.rstrip('/')}/admin/catalog/rebalance"
    nodes = [f"catalog-{index}" for index in range(1, node_count + 1)]
    request = Request(
        endpoint,
        data=json.dumps({"active_nodes": nodes}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=180) as response:
        topology = json.loads(response.read())
    if topology.get("active_nodes") != nodes:
        raise RuntimeError(f"catalog rebalance did not activate {nodes}")
    return topology


def aggregate_runs(
    runs: list[dict],
    *,
    node_count: int,
    args: argparse.Namespace,
    output_path: Path,
) -> dict:
    def median_of(field: str) -> float:
        return round(statistics.median(float(run[field]) for run in runs), 3)

    components = {}
    for field in ("app_ms", "catalog_ms", "availability_ms"):
        component_runs = [run["components"][field] for run in runs]
        components[field] = {
            "median_ms": round(
                statistics.median(float(item["median_ms"]) for item in component_runs),
                3,
            ),
            "p95_ms": round(
                statistics.median(float(item["p95_ms"]) for item in component_runs),
                3,
            ),
            "trial_medians_ms": [item["median_ms"] for item in component_runs],
            "sample_counts": [item["count"] for item in component_runs],
        }
    return {
        "url": args.url,
        "seed": args.seed,
        "requests": args.requests * len(runs),
        "requests_per_trial": args.requests,
        "workers": args.workers,
        "node_count": node_count,
        "successful_responses": sum(run["successful_responses"] for run in runs),
        "run_count": len(runs),
        "average_ms": median_of("average_ms"),
        "median_ms": median_of("median_ms"),
        "p95_ms": median_of("p95_ms"),
        "iqr_ms": median_of("iqr_ms"),
        "elapsed_seconds": median_of("elapsed_seconds"),
        "requests_per_second": median_of("requests_per_second"),
        "components": components,
        "trial_summaries": runs,
        "output_csv": str(output_path.relative_to(ROOT)),
    }


def run_comparison(args: argparse.Namespace, routes: list[tuple[str, str, str]]) -> int:
    output_path = (ROOT / args.output).resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    rows: list[dict] = []
    runs_by_nodes: dict[int, list[dict]] = {1: [], 2: []}
    explained: set[int] = set()
    api_url = args.url.rstrip("/")
    warmup_routes = routes[:args.warmup_requests]
    comparison_order: list[list[int]] = []

    try:
        for trial in range(1, args.compare_trials + 1):
            order = [1, 2] if trial % 2 else [2, 1]
            comparison_order.append(order)
            for position, node_count in enumerate(order, start=1):
                topology = set_active_nodes(api_url, node_count)
                if warmup_routes:
                    warmup, _ = run_requests(api_url, warmup_routes, args.workers)
                    if any(result["status"] != 200 for result in warmup):
                        raise RuntimeError(
                            f"warm-up search failed with {node_count} catalog nodes"
                        )

                results, elapsed = run_requests(api_url, routes, args.workers)
                run_summary = {
                    "trial": trial,
                    "sequence_order": position,
                    "node_count": node_count,
                    "year_nodes": topology.get("year_nodes", {}),
                    **summarize_run(results, elapsed),
                }
                runs_by_nodes[node_count].append(run_summary)
                rows.extend(
                    {
                        "trial": trial,
                        "sequence_order": position,
                        "node_count": node_count,
                        "seed": args.seed,
                        **result,
                    }
                    for result in results
                )
                if args.explain and node_count not in explained:
                    origin, destination, travel_day = ROUTES[0]
                    explain_query = urlencode(
                        {
                            "origin": origin,
                            "destination": destination,
                            "date": travel_day,
                        }
                    )
                    explain_url = (
                        f"{api_url}/admin/catalog/explain?{explain_query}"
                    )
                    with urlopen(explain_url, timeout=30) as response:
                        explain_data = json.loads(response.read())
                    explain_path = output_path.with_name(
                        f"{output_path.stem}-{'one-node' if node_count == 1 else 'two-nodes'}.explain.json"
                    )
                    explain_path.write_text(
                        json.dumps(explain_data, indent=2) + "\n",
                        encoding="utf-8",
                    )
                    run_summary["explain_file"] = str(
                        explain_path.relative_to(ROOT)
                    )
                    explained.add(node_count)
    finally:
        set_active_nodes(api_url, 2)

    fields = [
        "trial",
        "sequence_order",
        "node_count",
        "seed",
        "request",
        "origin",
        "destination",
        "date",
        "status",
        "response_ms",
        "app_ms",
        "catalog_ms",
        "availability_ms",
        "itinerary_count",
    ]
    write_results_csv(output_path, rows, fields)
    aggregate_summaries = {
        node_count: aggregate_runs(
            runs,
            node_count=node_count,
            args=args,
            output_path=output_path,
        )
        for node_count, runs in runs_by_nodes.items()
    }
    result_dir = ROOT / "results"
    one_node_path = result_dir / "search-one-node.summary.json"
    two_nodes_path = result_dir / "search-two-nodes.summary.json"
    one_node_path.write_text(
        json.dumps(aggregate_summaries[1], indent=2) + "\n", encoding="utf-8"
    )
    two_nodes_path.write_text(
        json.dumps(aggregate_summaries[2], indent=2) + "\n", encoding="utf-8"
    )
    summary = {
        "url": args.url,
        "seed": args.seed,
        "requests_per_trial": args.requests,
        "workers": args.workers,
        "warmup_requests_per_run": len(warmup_routes),
        "paired_trials": args.compare_trials,
        "comparison_order": comparison_order,
        "one_node": aggregate_summaries[1],
        "two_nodes": aggregate_summaries[2],
        "output_csv": str(output_path.relative_to(ROOT)),
        "one_node_summary_file": str(one_node_path.relative_to(ROOT)),
        "two_nodes_summary_file": str(two_nodes_path.relative_to(ROOT)),
    }
    summary_path = output_path.with_suffix(".summary.json")
    summary_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({**summary, "summary_file": str(summary_path)}, indent=2))
    expected = args.requests * args.compare_trials
    succeeded = all(
        aggregate_summaries[node_count]["successful_responses"] == expected
        for node_count in (1, 2)
    )
    return 0 if succeeded else 1


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Measure repeated API searches for catalog-node comparisons."
    )
    parser.add_argument("--url", default="http://127.0.0.1:8080")
    parser.add_argument("--requests", type=int, default=400)
    parser.add_argument("--workers", type=int, default=16)
    parser.add_argument("--seed", type=int, default=4340)
    parser.add_argument("--output", default="results/search-timing.csv")
    parser.add_argument("--explain", action="store_true")
    parser.add_argument(
        "--compare-trials",
        type=int,
        default=0,
        help="alternate one- and two-node topologies for this many paired trials",
    )
    parser.add_argument("--warmup-requests", type=int, default=25)
    return parser.parse_args()


def run_single(args: argparse.Namespace, routes: list[tuple[str, str, str]]) -> int:
    results, elapsed = run_requests(args.url.rstrip("/"), routes, args.workers)
    topology_url = f"{args.url.rstrip('/')}/admin/catalog/topology"
    with urlopen(topology_url, timeout=5) as response:
        topology = json.loads(response.read())
    node_count = len(topology["active_nodes"])
    output_path = (ROOT / args.output).resolve()
    write_results_csv(
        output_path,
        [
            {"node_count": node_count, "seed": args.seed, **result}
            for result in results
        ],
        [
            "request",
            "node_count",
            "seed",
            "origin",
            "destination",
            "date",
            "status",
            "response_ms",
            "app_ms",
            "catalog_ms",
            "availability_ms",
            "itinerary_count",
        ],
    )
    run_summary = summarize_run(results, elapsed)
    summary = {
        "url": args.url,
        "seed": args.seed,
        "requests": args.requests,
        "workers": args.workers,
        "node_count": node_count,
        **run_summary,
        "output_csv": str(output_path.relative_to(ROOT)),
    }
    summary_path = output_path.with_suffix(".summary.json")
    summary_path.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    if args.explain:
        origin, destination, travel_day = ROUTES[0]
        explain_query = urlencode(
            {"origin": origin, "destination": destination, "date": travel_day}
        )
        explain_url = (
            f"{args.url.rstrip('/')}/admin/catalog/explain?{explain_query}"
        )
        with urlopen(explain_url, timeout=30) as response:
            explain_data = json.loads(response.read())
        explain_path = output_path.with_suffix(".explain.json")
        explain_path.write_text(
            json.dumps(explain_data, indent=2) + "\n",
            encoding="utf-8",
        )
        summary["explain_file"] = str(explain_path.relative_to(ROOT))
        summary_path.write_text(
            json.dumps(summary, indent=2) + "\n",
            encoding="utf-8",
        )
    print(json.dumps({**summary, "summary_file": str(summary_path)}, indent=2))
    return 1 if summary["successful_responses"] != args.requests else 0


def main() -> int:
    args = parse_args()
    if (
        args.requests < 1
        or args.workers < 1
        or args.compare_trials < 0
        or args.warmup_requests < 0
    ):
        raise ValueError(
            "requests/workers must be positive and trial counts non-negative"
        )
    rng = random.Random(args.seed)
    routes = [rng.choice(ROUTES) for _ in range(args.requests)]
    if args.compare_trials:
        return run_comparison(args, routes)
    return run_single(args, routes)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, ValueError, HTTPError) as exc:
        print(f"search benchmark failed: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
