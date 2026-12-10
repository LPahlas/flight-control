import sys
from pathlib import Path

sys.path.insert(
    0, str(Path(__file__).resolve().parents[1] / "airline" / "scripts")
)

from benchmark_search import parse_server_timing, summarize_run  # noqa: E402


def test_server_timing_parser_reads_each_named_stage():
    assert parse_server_timing(
        "catalog;dur=2.5, availability;dur=1.25, app;dur=6.0"
    ) == {
        "catalog": 2.5,
        "availability": 1.25,
        "app": 6.0,
    }


def test_run_summary_keeps_server_stage_metrics_separate_from_round_trip():
    results = [
        {
            "status": 200,
            "response_ms": 12.0,
            "app_ms": 8.0,
            "catalog_ms": 3.0,
            "availability_ms": 2.0,
        },
        {
            "status": 200,
            "response_ms": 16.0,
            "app_ms": 10.0,
            "catalog_ms": 4.0,
            "availability_ms": 3.0,
        },
    ]

    summary = summarize_run(results, 0.02)

    assert summary["successful_responses"] == 2
    assert summary["median_ms"] == 14.0
    assert summary["components"]["catalog_ms"]["median_ms"] == 3.5
    assert summary["components"]["availability_ms"]["median_ms"] == 2.5
    assert summary["components"]["app_ms"]["median_ms"] == 9.0
