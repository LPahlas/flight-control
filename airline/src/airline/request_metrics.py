from __future__ import annotations

from collections import defaultdict, deque
from statistics import mean
from threading import Lock


class RequestMetrics:
    def __init__(self, maximum_samples: int = 2000) -> None:
        self._samples: dict[str, deque[float]] = defaultdict(
            lambda: deque(maxlen=maximum_samples)
        )
        self._lock = Lock()

    def record(self, operation: str, duration_ms: float) -> None:
        with self._lock:
            self._samples[operation].append(duration_ms)

    def snapshot(self) -> dict[str, dict[str, float | int]]:
        with self._lock:
            samples = {key: list(values) for key, values in self._samples.items()}
        result: dict[str, dict[str, float | int]] = {}
        for operation, values in samples.items():
            ordered = sorted(values)
            result[operation] = {
                "count": len(values),
                "average_ms": mean(values),
                "p50_ms": _percentile(ordered, 0.50),
                "p95_ms": _percentile(ordered, 0.95),
            }
        return result


def _percentile(ordered: list[float], percentile: float) -> float:
    if not ordered:
        return 0.0
    index = min(len(ordered) - 1, int((len(ordered) - 1) * percentile))
    return ordered[index]
