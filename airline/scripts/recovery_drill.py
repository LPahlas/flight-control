from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[2]


def compose(
    project: str,
    *args: str,
    env: dict[str, str] | None = None,
) -> str:
    result = subprocess.run(
        ["docker", "compose", "--project-name", project, *args],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    return result.stdout.strip()


def get_json(url: str, timeout: float = 3) -> dict:
    with urlopen(url, timeout=timeout) as response:
        body = json.loads(response.read())
    if not isinstance(body, dict):
        raise ValueError(f"{url} returned a non-object response")
    return body


def confirmed_bookings(api_url: str) -> dict[str, dict]:
    offset = 0
    result: dict[str, dict] = {}
    while True:
        page = get_json(f"{api_url}/admin/bookings?offset={offset}&limit=500")
        for booking in page["bookings"]:
            if booking["status"] == "confirmed":
                result[booking["booking_id"]] = booking
        offset += len(page["bookings"])
        if offset >= int(page["total"]) or not page["bookings"]:
            return result


def wait_for_health(api_url: str, timeout_seconds: int) -> float:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        try:
            with urlopen(f"{api_url}/health", timeout=2) as response:
                if response.status == 200:
                    return time.monotonic()
        except (HTTPError, URLError, TimeoutError, OSError):
            pass
        time.sleep(0.25)
    raise TimeoutError(
        f"airline API did not become healthy within {timeout_seconds} seconds"
    )


def wait_for_new_confirmed_booking(api_url: str, baseline: int, timeout_seconds: int) -> int:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        try:
            stats = get_json(f"{api_url}/admin/stats")
            current = int(stats["bookings_confirmed"])
            if current > baseline:
                return current
        except (HTTPError, URLError, TimeoutError, OSError, KeyError, ValueError):
            pass
        time.sleep(0.25)
    raise TimeoutError(
        "no new confirmed booking appeared during the live-load check within "
        f"{timeout_seconds} seconds; primary was not stopped"
    )


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Promote a booking standby and measure recovery and booking loss."
    )
    parser.add_argument(
        "--project",
        required=True,
        help="isolated Docker Compose project name used for this recovery trial",
    )
    parser.add_argument("--port", type=int, default=8080, help="published API port")
    parser.add_argument("--timeout", type=int, default=180, help="recovery wait limit")
    parser.add_argument(
        "--mode",
        choices=("synchronous", "asynchronous"),
        default="synchronous",
        help="replication mode to validate before the failure",
    )
    parser.add_argument(
        "--load-report",
        help="JSON summary produced by booking_load.py during this trial",
    )
    parser.add_argument(
        "--load-report-timeout",
        type=int,
        default=300,
        help="seconds to wait for the background booking-load report after recovery",
    )
    parser.add_argument(
        "--load-activity-timeout",
        type=int,
        default=30,
        help="seconds to wait for a new confirmed booking before stopping the primary",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    if args.port < 1 or args.port > 65535:
        raise ValueError("port must be between 1 and 65535")
    if args.timeout < 1:
        raise ValueError("timeout must be positive")
    if args.load_report_timeout < 1:
        raise ValueError("load report timeout must be positive")
    if args.load_activity_timeout < 1:
        raise ValueError("load activity timeout must be positive")

    api_url = f"http://127.0.0.1:{args.port}"
    load_path = Path(args.load_report).resolve() if args.load_report else None
    if load_path is not None and load_path.exists():
        raise RuntimeError(
            f"load report already exists: {load_path}. Start a fresh booking_load.py "
            "run and launch this drill before that run ends."
        )
    replication = get_json(f"{api_url}/admin/cluster/replication")
    if replication["mode"] != args.mode:
        raise RuntimeError(
            f"expected {args.mode} replication; current mode is {replication['mode']}"
        )
    standby = next(
        (
            row
            for row in replication["standbys"]
            if row["state"] == "streaming"
        ),
        None,
    )
    expected_sync_state = "sync" if args.mode == "synchronous" else "async"
    if (
        standby is None
        or standby["sync_state"] != expected_sync_state
    ):
        raise RuntimeError(
            f"a standby must be streaming with sync_state={expected_sync_state}"
        )
    before = confirmed_bookings(api_url)
    if not before:
        raise RuntimeError(
            "no confirmed bookings exist before the drill; run a successful preflight first"
        )
    load_activity_confirmed = None
    if load_path is not None:
        load_activity_confirmed = wait_for_new_confirmed_booking(
            api_url, len(before), args.load_activity_timeout
        )
    failover_started = datetime.now(timezone.utc)
    timer_started = time.monotonic()
    compose(args.project, "stop", "db")
    compose(
        args.project,
        "exec",
        "-T",
        "-u",
        "postgres",
        "db-standby",
        "pg_ctl",
        "promote",
        "-D",
        "/var/lib/postgresql/data",
        "-w",
    )
    compose(
        args.project,
        "exec",
        "-T",
        "-u",
        "postgres",
        "db-standby",
        "touch",
        "/var/lib/postgresql/data/.promoted",
    )
    env = os.environ.copy()
    env["AIRLINE_DB_HOST"] = "db-standby"
    env["AIRLINE_REPLICATION_MODE"] = "asynchronous"
    env["AIRLINE_PORT"] = str(args.port)
    compose(
        args.project,
        "up",
        "-d",
        "--no-deps",
        "--force-recreate",
        "airline",
        env=env,
    )
    healthy_at = wait_for_health(api_url, args.timeout)
    healthy_at_utc = datetime.now(timezone.utc)
    post_failover_replication = get_json(f"{api_url}/admin/cluster/replication")
    after = confirmed_bookings(api_url)
    lost_ids = sorted(set(before).difference(after))
    recovery_seconds = healthy_at - timer_started
    load_report = None
    if load_path is not None:
        report_deadline = time.monotonic() + args.load_report_timeout
        while not load_path.exists() and time.monotonic() < report_deadline:
            time.sleep(0.25)
        if not load_path.exists():
            raise TimeoutError(f"booking-load report did not appear: {load_path}")
        load_report = json.loads(load_path.read_text(encoding="utf-8"))
        if int(load_report.get("bookings", 0)) < 1:
            raise RuntimeError(
                "booking-load report contains no confirmed booking successes; "
                "this trial is invalid"
            )
    report = {
        "project": args.project,
        "api_url": api_url,
        "replication_mode_before_failover": args.mode,
        "replication_standbys_before_failover": replication["standbys"],
        "replication_mode_after_failover": post_failover_replication["mode"],
        "failover_started_at": failover_started.isoformat(),
        "api_healthy_at": healthy_at_utc.isoformat(),
        "recovery_seconds": round(recovery_seconds, 3),
        "confirmed_before": len(before),
        "load_activity_confirmed_total_before_failover": load_activity_confirmed,
        "confirmed_after": len(after),
        "lost_confirmed_booking_ids": lost_ids,
        "lost_confirmed_bookings": len(lost_ids),
        "booking_load": load_report,
    }
    results_dir = ROOT / "results"
    results_dir.mkdir(exist_ok=True)
    report_path = results_dir / (
        f"recovery-{args.project}-{failover_started.strftime('%Y%m%dT%H%M%SZ')}.json"
    )
    report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({**report, "report_file": str(report_path)}, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (
        HTTPError,
        OSError,
        RuntimeError,
        TimeoutError,
        ValueError,
        subprocess.CalledProcessError,
    ) as exc:
        print(f"recovery drill failed: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
