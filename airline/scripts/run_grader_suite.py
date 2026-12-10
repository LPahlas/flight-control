from __future__ import annotations

import argparse
import csv
import json
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run Flight Control tests 2-5 with one seed and save JSON results."
    )
    parser.add_argument("--url", default="http://127.0.0.1:8080")
    parser.add_argument("--seed", type=int, default=4340)
    parser.add_argument("--label", required=True, help="result group, e.g. project2")
    parser.add_argument(
        "--tests",
        type=int,
        nargs="+",
        choices=(2, 3, 4, 5),
        default=(2, 3, 4, 5),
    )
    parser.add_argument("--output-dir", default="results/grader")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    output_dir = (ROOT / args.output_dir / args.label).resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    failed = False
    for test_number in args.tests:
        command = [
            "uv",
            "run",
            "flightcontrol",
            "test",
            "--url",
            args.url,
            "--test",
            str(test_number),
            "--seed",
            str(args.seed),
            "--json",
        ]
        result = subprocess.run(
            command,
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        try:
            data = json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise RuntimeError(
                f"Flight Control test {test_number} did not return JSON; "
                f"exit={result.returncode}, stderr={result.stderr.strip()}"
            ) from exc
        path = output_dir / f"test-{test_number}-seed-{args.seed}.json"
        path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        rows.append(
            {
                "label": args.label,
                "seed": args.seed,
                "test": test_number,
                "score": data.get("score"),
                "gates_ok": data.get("gates_ok"),
                "summary": data.get("summary", ""),
                "result_file": str(path.relative_to(ROOT)),
            }
        )
        print(
            f"test={test_number} score={data.get('score')} "
            f"gates_ok={data.get('gates_ok')} summary={data.get('summary', '')}"
        )
        if result.returncode:
            failed = True
            print(
                f"Flight Control test {test_number} exited with "
                f"{result.returncode}: {result.stderr.strip()}",
                file=sys.stderr,
            )
        if data.get("gates_ok") is False:
            failed = True

    summary_path = output_dir / "summary.csv"
    with summary_path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    print(f"Saved results to {summary_path}")
    return 1 if failed else 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
        print(f"grader suite failed: {exc}", file=sys.stderr)
        raise SystemExit(1) from exc
