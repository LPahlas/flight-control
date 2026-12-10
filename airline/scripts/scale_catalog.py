from __future__ import annotations

import argparse
import json
from http.client import RemoteDisconnected
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from airline.cluster_config import (  # type: ignore[reportMissingImports]
    load_settings,
    memory_limited_node_count,
)
from airline.scaling import NodeMetrics, ScalingPolicy  # type: ignore[reportMissingImports]


ROOT = Path(__file__).resolve().parents[2]
BYTE_UNITS = {
    "B": 1,
    "KB": 1000,
    "MB": 1000**2,
    "GB": 1000**3,
    "TB": 1000**4,
    "KIB": 1024,
    "MIB": 1024**2,
    "GIB": 1024**3,
    "TIB": 1024**4,
}


def command(*args: str) -> str:
    try:
        result = subprocess.run(
            args,
            cwd=ROOT,
            check=True,
            capture_output=True,
            text=True,
        )
    except subprocess.CalledProcessError as exc:
        raise RuntimeError(
            f"command {args!r} failed: {exc.stderr.strip() or exc.stdout.strip()}"
        ) from exc
    return result.stdout.strip()


class CoordinatorUnavailable(RuntimeError):
    """The airline API could not be reached after retrying transient failures."""


def request_json(
    url: str,
    *,
    payload: dict | None = None,
    timeout_seconds: float | None = None,
) -> dict:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request = Request(
        url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST" if payload is not None else "GET",
    )
    timeout = timeout_seconds or (180 if payload is not None else 10)
    attempts = 2 if payload is not None else 5
    last_error: Exception | None = None
    for attempt in range(attempts):
        try:
            with urlopen(request, timeout=timeout) as response:
                result = json.loads(response.read())
            break
        except HTTPError as exc:
            if exc.code < 500:
                raise RuntimeError(
                    f"airline coordinator returned HTTP {exc.code} for {url}"
                ) from exc
            last_error = exc
        except (RemoteDisconnected, ConnectionResetError, TimeoutError, URLError) as exc:
            last_error = exc
        except json.JSONDecodeError as exc:
            raise RuntimeError(
                f"airline coordinator returned invalid JSON for {url}"
            ) from exc

        if attempt < attempts - 1:
            time.sleep(min(0.5 * (2**attempt), 4.0))
    else:
        raise CoordinatorUnavailable(
            f"airline coordinator unavailable at {url} after {attempts} attempts: {last_error}"
        ) from last_error

    if not isinstance(result, dict):
        raise RuntimeError(f"airline coordinator returned a non-object response for {url}")
    return result


def parse_bytes(value: str) -> float:
    match = re.search(r"([\d.]+)\s*([KMGT]?i?B)", value, re.IGNORECASE)
    if match is None:
        raise ValueError(f"cannot parse Docker memory value {value!r}")
    unit = match.group(2).upper()
    return float(match.group(1)) * BYTE_UNITS[unit]


def read_node_metrics(
    node_id: str,
    flight_rows: int,
) -> NodeMetrics:
    container_id = command("docker", "compose", "ps", "-q", node_id)
    if not container_id:
        raise RuntimeError(f"active catalog node {node_id} has no running container")
    output = command(
        "docker",
        "stats",
        "--no-stream",
        "--format",
        "{{.CPUPerc}};{{.MemUsage}}",
        container_id,
    )
    try:
        cpu_text, memory_text = output.split(";", 1)
        used_text, limit_text = memory_text.split("/", 1)
        cpu = float(cpu_text.strip().rstrip("%")) / 100
        ram = parse_bytes(used_text) / parse_bytes(limit_text)
    except (ValueError, ZeroDivisionError) as exc:
        raise RuntimeError(f"could not parse Docker metrics for {node_id}: {output}") from exc
    return NodeMetrics(node_id, cpu, ram, flight_rows)


def await_healthy(node_id: str, timeout_seconds: int = 60) -> None:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        container_id = command("docker", "compose", "ps", "-q", node_id)
        if container_id:
            status = command(
                "docker",
                "inspect",
                "--format",
                "{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}",
                container_id,
            )
            if status == "healthy":
                return
            if status in {"exited", "dead"}:
                raise RuntimeError(f"{node_id} container entered state {status}")
        time.sleep(0.5)
    raise TimeoutError(f"{node_id} did not become healthy within {timeout_seconds} seconds")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Scale catalog shards using the configured CPU/RAM policy."
    )
    parser.add_argument(
        "--url",
        default=f"http://127.0.0.1:{os.environ.get('AIRLINE_PORT', '8080')}",
        help="airline API base URL",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    settings = load_settings()
    if settings.catalog.mode != "automatic":
        raise RuntimeError(
            "set catalog.mode = 'automatic' in airline/cluster.toml to run autoscaling"
        )
    base_url = args.url.rstrip("/")
    interval = settings.scaling.sample_interval_ms / 1000
    policy = ScalingPolicy(
        settings.scaling,
        minimum_nodes=settings.catalog.automatic_minimum_nodes,
        minimum_flights_per_node=settings.catalog.minimum_flights_per_node,
    )
    host_memory_bytes = int(command("docker", "info", "--format", "{{.MemTotal}}"))
    host_memory_mib = host_memory_bytes // (1024 * 1024)
    max_nodes = memory_limited_node_count(host_memory_mib, settings.catalog)
    print(
        f"Catalog scaler active: max={max_nodes}/{settings.catalog.pool_slots} nodes "
        f"from Docker memory {host_memory_mib} MiB."
    )
    if max_nodes < settings.catalog.automatic_minimum_nodes:
        raise RuntimeError(
            "Docker host memory does not satisfy the configured reserve and "
            "minimum catalog-node count"
        )

    while True:
        try:
            topology = request_json(f"{base_url}/admin/catalog/topology")
        except CoordinatorUnavailable as exc:
            print(f"{exc}; keeping current topology and retrying.", file=sys.stderr)
            time.sleep(interval)
            continue
        active = topology["active_nodes"]
        counts = topology["flight_counts"]
        nodes = [
            read_node_metrics(node_id, int(counts[node_id]))
            for node_id in active
        ]
        latency = request_json(f"{base_url}/admin/cluster/metrics")
        booking_metrics = latency.get("bookings", {})
        transaction_ms = float(booking_metrics.get("p95_ms", 0))
        average_transaction_ms = float(booking_metrics.get("average_ms", 0))
        action = policy.observe(
            nodes,
            maximum_nodes=max_nodes,
            now=time.monotonic(),
            transaction_ms=transaction_ms,
            average_transaction_ms=average_transaction_ms,
        )
        print(
            f"active={len(active)} avg_cpu={sum(n.cpu_fraction for n in nodes) / len(nodes):.1%} "
            f"max_ram={max(n.ram_fraction for n in nodes):.1%} "
            f"booking_p95={transaction_ms:.1f}ms action={action or 'none'}"
        )

        if action and action.direction == "up":
            available = [
                f"catalog-{slot}"
                for slot in range(1, settings.catalog.pool_slots + 1)
                if f"catalog-{slot}" not in active
            ]
            if available:
                new_node = available[0]
                command(
                    "docker",
                    "compose",
                    "--profile",
                    "catalog-extra",
                    "up",
                    "-d",
                    new_node,
                )
                await_healthy(new_node)
                result = request_json(
                    f"{base_url}/admin/catalog/rebalance",
                    payload={"active_nodes": [*active, new_node]},
                )
                print(f"added {new_node}: {json.dumps(result, sort_keys=True)}")
        elif action and action.direction == "down" and action.node_id:
            remaining = [node_id for node_id in active if node_id != action.node_id]
            result = request_json(
                f"{base_url}/admin/catalog/rebalance",
                payload={"active_nodes": remaining},
            )
            command("docker", "compose", "stop", action.node_id)
            print(f"stopped {action.node_id}: {json.dumps(result, sort_keys=True)}")

        time.sleep(interval)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nCatalog scaler stopped.")
    except (RuntimeError, ValueError, TimeoutError, subprocess.CalledProcessError) as exc:
        print(f"catalog scaler failed: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
