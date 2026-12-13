from __future__ import annotations

import argparse
import csv
import json
import sys
from html import escape
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
COLORS = ("#2864a5", "#e07a24", "#32804a", "#7650a1", "#626b75")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build SVG charts from saved grader, search, and failover results."
    )
    parser.add_argument("--project2", default="results/grader/project2/summary.csv")
    parser.add_argument("--project3", default="results/grader/project3/summary.csv")
    parser.add_argument("--one-node", default="results/search-one-node.summary.json")
    parser.add_argument("--two-nodes", default="results/search-two-nodes.summary.json")
    parser.add_argument(
        "--recovery",
        nargs="+",
        default=None,
        help="recovery JSON reports; defaults to results/recovery-*.json",
    )
    parser.add_argument("--output-dir", default="results/figures")
    return parser.parse_args()


def resolve(path: str) -> Path:
    return (ROOT / path).resolve()


def grader_results(path: Path) -> tuple[int, dict[str, float]]:
    with path.open(newline="", encoding="utf-8") as file:
        rows = list(csv.DictReader(file))
    seeds = {int(row["seed"]) for row in rows}
    if len(seeds) != 1:
        raise ValueError(f"{path} must contain exactly one seed")
    scores = {
        f"Test {row['test']}": float(row["score"])
        for row in rows
        if row.get("score") not in {"", "None", None}
    }
    expected = {f"Test {number}" for number in (2, 3, 4, 5)}
    if set(scores) != expected:
        raise ValueError(f"{path} must include scored tests 2, 3, 4, and 5")
    return next(iter(seeds)), scores


def read_json(path: Path) -> dict:
    with path.open(encoding="utf-8") as file:
        data = json.load(file)
    if not isinstance(data, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return data


def load_test_two_steps(summary_path: Path, seed: int) -> list[dict]:
    path = summary_path.parent / f"test-2-seed-{seed}.json"
    data = read_json(path)
    steps = data.get("steps")
    if not isinstance(steps, list) or not steps:
        raise ValueError(f"{path} must contain Flight Control test 2 load steps")
    for step in steps:
        if "rate" not in step or "p95_server_ms" not in step:
            raise ValueError(f"{path} contains an incomplete load step")
    return steps


def chart_svg(
    *,
    title: str,
    subtitle: str,
    categories: list[str],
    series: list[tuple[str, list[float]]],
    y_label: str,
    output: Path,
    maximum: float,
) -> None:
    width, height = 960, 540
    left, right, top, bottom = 85, 35, 85, 100
    plot_width = width - left - right
    plot_height = height - top - bottom
    maximum = max(maximum, 0.001)
    elements = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">',
        '<rect width="100%" height="100%" fill="white"/>',
        f'<text x="{width / 2}" y="32" text-anchor="middle" font-family="Arial" font-size="22" font-weight="bold">{escape(title)}</text>',
        f'<text x="{width / 2}" y="56" text-anchor="middle" font-family="Arial" font-size="13" fill="#444">{escape(subtitle)}</text>',
    ]
    for tick in range(6):
        fraction = tick / 5
        y = top + plot_height * (1 - fraction)
        value = maximum * fraction
        elements.append(
            f'<line x1="{left}" y1="{y:.1f}" x2="{left + plot_width}" y2="{y:.1f}" stroke="#d7dce2"/>'
        )
        elements.append(
            f'<text x="{left - 10}" y="{y + 4:.1f}" text-anchor="end" font-family="Arial" font-size="12" fill="#333">{value:.2f}</text>'
        )
    elements.extend(
        [
            f'<line x1="{left}" y1="{top}" x2="{left}" y2="{top + plot_height}" stroke="#333"/>',
            f'<line x1="{left}" y1="{top + plot_height}" x2="{left + plot_width}" y2="{top + plot_height}" stroke="#333"/>',
            f'<text transform="translate(22 {top + plot_height / 2}) rotate(-90)" text-anchor="middle" font-family="Arial" font-size="13">{escape(y_label)}</text>',
        ]
    )
    group_width = plot_width / max(1, len(categories))
    series_width = min(42, group_width / max(1, len(series)) * 0.72)
    for category_index, category in enumerate(categories):
        group_center = left + group_width * (category_index + 0.5)
        elements.append(
            f'<text x="{group_center:.1f}" y="{top + plot_height + 24}" text-anchor="middle" font-family="Arial" font-size="13">{escape(category)}</text>'
        )
        total_width = series_width * len(series)
        for series_index, (name, values) in enumerate(series):
            if category_index >= len(values):
                continue
            value = max(0, values[category_index])
            bar_height = value / maximum * plot_height
            x = group_center - total_width / 2 + series_index * series_width
            y = top + plot_height - bar_height
            color = COLORS[series_index % len(COLORS)]
            elements.append(
                f'<rect x="{x:.1f}" y="{y:.1f}" width="{series_width * 0.82:.1f}" height="{bar_height:.1f}" fill="{color}"/>'
            )
            value_label = f"{value:.0f}" if value == 0 else f"{value:.2f}"
            label_y = y - 5 if value > 0 else top + plot_height - 6
            elements.append(
                f'<text x="{x + series_width * 0.41:.1f}" y="{label_y:.1f}" text-anchor="middle" font-family="Arial" font-size="10">{value_label}</text>'
            )
    legend_y = height - 34
    legend_width = 170
    total_legend_width = len(series) * legend_width
    legend_start = max(left, (width - total_legend_width) / 2)
    for index, (name, _) in enumerate(series):
        x = legend_start + index * legend_width
        color = COLORS[index % len(COLORS)]
        elements.append(
            f'<rect x="{x:.1f}" y="{legend_y - 11}" width="14" height="14" fill="{color}"/>'
        )
        elements.append(
            f'<text x="{x + 20:.1f}" y="{legend_y}" font-family="Arial" font-size="12">{escape(name)}</text>'
        )
    elements.append("</svg>")
    output.write_text("\n".join(elements) + "\n", encoding="utf-8")


def main() -> int:
    args = parse_args()
    output_dir = resolve(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    p2_seed, p2_scores = grader_results(resolve(args.project2))
    p3_seed, p3_scores = grader_results(resolve(args.project3))
    if p2_seed != p3_seed:
        raise ValueError("Project 2 and Project 3 grader runs must use the same seed")
    p2_load = load_test_two_steps(resolve(args.project2), p2_seed)
    p3_load = load_test_two_steps(resolve(args.project3), p3_seed)
    p2_rates = [int(step["rate"]) for step in p2_load]
    p3_rates = [int(step["rate"]) for step in p3_load]
    if p2_rates != p3_rates:
        raise ValueError("Project 2 and Project 3 load steps must use the same rates")
    categories = [f"Test {number}" for number in (2, 3, 4, 5)]
    chart_svg(
        title="Project 2 vs Project 3 Flight Control scores",
        subtitle="Same seed and grader tests; compare only equivalent runs",
        categories=categories,
        series=[
            ("Project 2", [p2_scores.get(test, 0) for test in categories]),
            ("Project 3", [p3_scores.get(test, 0) for test in categories]),
        ],
        y_label="Score (0–1)",
        output=output_dir / "grader-ab.svg",
        maximum=1,
    )
    chart_svg(
        title="Flight Control Test 2: p95 latency by offered load",
        subtitle=(
            f"Seed {p2_seed}; server-side p95 at each offered request rate"
        ),
        categories=[f"{rate}/s" for rate in p2_rates],
        series=[
            ("Project 2", [float(step["p95_server_ms"]) for step in p2_load]),
            ("Project 3", [float(step["p95_server_ms"]) for step in p3_load]),
        ],
        y_label="p95 server latency (ms)",
        output=output_dir / "grader-load-p95.svg",
        maximum=max(
            float(step["p95_server_ms"]) for step in [*p2_load, *p3_load]
        )
        * 1.15,
    )

    one_node = read_json(resolve(args.one_node))
    two_nodes = read_json(resolve(args.two_nodes))
    if one_node["node_count"] != 1 or two_nodes["node_count"] != 2:
        raise ValueError("search reports must represent one-node and two-node runs")
    if (
        one_node["successful_responses"] != one_node["requests"]
        or two_nodes["successful_responses"] != two_nodes["requests"]
    ):
        raise ValueError("both catalog search workloads must have only successful responses")
    for key in ("seed", "requests", "workers"):
        if one_node[key] != two_nodes[key]:
            raise ValueError(f"search runs must use the same {key}")
    run_count = min(
        int(one_node.get("run_count", 1)),
        int(two_nodes.get("run_count", 1)),
    )
    run_note = (
        f"Median of {run_count} alternating trials; "
        f"{one_node.get('requests_per_trial', one_node['requests'])} requests/run"
        if run_count > 1
        else f"Same {one_node['requests']} request workload"
    )
    catalog_metrics = [
        ("Median", [float(one_node["median_ms"]), float(two_nodes["median_ms"])]),
        ("p95", [float(one_node["p95_ms"]), float(two_nodes["p95_ms"])]),
        ("IQR", [float(one_node["iqr_ms"]), float(two_nodes["iqr_ms"])]),
    ]
    chart_svg(
        title="Catalog search latency",
        subtitle=(
            f"{run_note}, {one_node['workers']} workers; values in milliseconds"
        ),
        categories=["One catalog node", "Two catalog nodes"],
        series=catalog_metrics,
        y_label="Latency (ms)",
        output=output_dir / "catalog-latency.svg",
        maximum=max(value for _, values in catalog_metrics for value in values) * 1.15,
    )
    one_trials = one_node.get("trial_summaries", [])
    two_trials = two_nodes.get("trial_summaries", [])
    if one_trials and len(one_trials) == len(two_trials):
        trial_series = [
            (
                f"Trial {index}",
                [
                    float(one_trials[index - 1]["p95_ms"]),
                    float(two_trials[index - 1]["p95_ms"]),
                ],
            )
            for index in range(1, len(one_trials) + 1)
        ]
        chart_svg(
            title="Catalog search p95 by trial",
            subtitle=(
                f"{len(one_trials)} alternating trials; p95 response time in "
                "milliseconds"
            ),
            categories=["One catalog node", "Two catalog nodes"],
            series=trial_series,
            y_label="p95 latency (ms)",
            output=output_dir / "catalog-trials.svg",
            maximum=max(value for _, values in trial_series for value in values) * 1.15,
        )
    if one_node.get("components") and two_nodes.get("components"):
        component_series = [
            (
                label,
                [
                    float(one_node["components"][field]["median_ms"]),
                    float(two_nodes["components"][field]["median_ms"]),
                ],
            )
            for label, field in (
                ("API total", "app_ms"),
                ("Catalog", "catalog_ms"),
                ("Seat lookup", "availability_ms"),
            )
        ]
        chart_svg(
            title="Search component timing",
            subtitle=(
                "Median server timing per request; API total includes the "
                "catalog and seat lookup"
            ),
            categories=["One catalog node", "Two catalog nodes"],
            series=component_series,
            y_label="Latency (ms)",
            output=output_dir / "catalog-components.svg",
            maximum=max(
                value for _, values in component_series for value in values
            )
            * 1.15,
        )

    if args.recovery:
        recovery_paths = [resolve(path) for path in args.recovery]
    else:
        # Ignore exploratory runs with a different duration or too little
        # completed booking traffic to compare meaningfully. The historical
        # controlled cohort uses 60-second loads and at least 500 bookings.
        recovery_paths = []
        for path in sorted((ROOT / "results").glob("recovery-*.json")):
            item = read_json(path)
            load = item.get("booking_load") or {}
            if (
                int(load.get("duration_seconds", 0)) == 60
                and int(load.get("workers", 0)) == 8
                and int(load.get("bookings", 0)) >= 500
                and int(load.get("errors", 0)) <= 1
                and int(load.get("all_write_commit_latency_ms", {}).get("count", 0)) > 0
            ):
                recovery_paths.append(path)
    if not recovery_paths:
        raise ValueError("no comparable recovery reports found; pass --recovery report.json ...")
    recovery_pairs = [(path, read_json(path)) for path in recovery_paths]
    recovery_pairs.sort(
        key=lambda pair: (
            0 if pair[1]["replication_mode_before_failover"] == "synchronous" else 1,
            pair[1]["project"],
        )
    )
    recovery_paths = [path for path, _ in recovery_pairs]
    recovery_data = [item for _, item in recovery_pairs]
    recovery_modes = [
        item["replication_mode_before_failover"] for item in recovery_data
    ]
    if recovery_modes.count("synchronous") < 2 or recovery_modes.count("asynchronous") < 2:
        raise ValueError("include at least two synchronous and two asynchronous recovery reports")
    durations = {int((item.get("booking_load") or {}).get("duration_seconds", 0)) for item in recovery_data}
    workers = {int((item.get("booking_load") or {}).get("workers", 0)) for item in recovery_data}
    if len(durations) != 1 or len(workers) != 1 or 0 in workers:
        raise ValueError("recovery reports must use the same recorded load duration and worker count")
    mode_indices = {"synchronous": 0, "asynchronous": 0}
    labels = []
    for item in recovery_data:
        mode = item["replication_mode_before_failover"]
        mode_indices[mode] += 1
        labels.append(
            f"{'sync' if mode == 'synchronous' else 'async'} {mode_indices[mode]}"
        )
    recovery_seconds = [
        float(item["recovery_seconds"]) for item in recovery_data
    ]
    lost_bookings = [
        float(item["lost_confirmed_bookings"]) for item in recovery_data
    ]
    load_errors = [
        float((item.get("booking_load") or {}).get("errors", 0))
        for item in recovery_data
    ]
    chart_svg(
        title="Booking failover recovery time",
        subtitle="Time from primary stop until the API is healthy on the promoted standby",
        categories=labels,
        series=[("Recovery seconds", recovery_seconds)],
        y_label="Seconds",
        output=output_dir / "recovery-time.svg",
        maximum=max(recovery_seconds) * 1.15,
    )
    chart_svg(
        title="Booking-load client errors during failover trials",
        subtitle=(
            "Client-reported errors during the measured load, including requests interrupted around promotion"
        ),
        categories=labels,
        series=[("Load errors", load_errors)],
        y_label="Request error count",
        output=output_dir / "recovery-errors.svg",
        maximum=max(1, max(load_errors) * 1.15),
    )
    chart_svg(
        title="Confirmed bookings missing after failover",
        subtitle="Count of previously confirmed booking IDs absent after promotion",
        categories=labels,
        series=[("Lost bookings", lost_bookings)],
        y_label="Booking count",
        output=output_dir / "recovery-loss.svg",
        maximum=max(1, max(lost_bookings) * 1.15),
    )
    if any(item.get("booking_load") is None for item in recovery_data):
        raise ValueError("each recovery report must include its booking-load latency report")
    if any(
        not item["booking_load"].get("booking_commit_latency_ms", {}).get("count")
        for item in recovery_data
    ):
        raise ValueError(
            "each selected recovery report needs measured booking commit latency; "
            "rerun booking_load.py with the updated API"
        )
    commit_latency_series = [
        (
            "Median",
            [
                float(item["booking_load"]["booking_commit_latency_ms"]["median"])
                for item in recovery_data
            ],
        ),
        (
            "p95",
            [
                float(item["booking_load"]["booking_commit_latency_ms"]["p95"])
                for item in recovery_data
            ],
        ),
    ]
    chart_svg(
        title="Booking transaction commit latency",
        subtitle=(
            "Time spent in PostgreSQL COMMIT; synchronous mode includes standby WAL acknowledgement"
        ),
        categories=labels,
        series=commit_latency_series,
        y_label="Commit latency (ms)",
        output=output_dir / "commit-latency.svg",
        maximum=max(value for _, values in commit_latency_series for value in values) * 1.15,
    )
    booking_latency_series = [
        (
            "Median",
            [
                float(item["booking_load"]["booking_server_timing_ms"]["median"])
                for item in recovery_data
            ],
        ),
        (
            "p95",
            [
                float(item["booking_load"]["booking_server_timing_ms"]["p95"])
                for item in recovery_data
            ],
        ),
    ]
    chart_svg(
        title="Booking response latency during failover trials",
        subtitle=(
            f"Booking API response timing during {next(iter(durations))}s load runs; "
            "this is not commit-only latency"
        ),
        categories=labels,
        series=booking_latency_series,
        y_label="Latency (ms)",
        output=output_dir / "booking-latency.svg",
        maximum=max(value for _, values in booking_latency_series for value in values) * 1.15,
    )
    print(f"Saved presentation figures to {output_dir}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, KeyError, ValueError, json.JSONDecodeError) as exc:
        print(f"figure generation failed: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
