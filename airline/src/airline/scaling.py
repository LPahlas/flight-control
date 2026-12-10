from __future__ import annotations

from dataclasses import dataclass

from .cluster_config import ScalingSettings, evaluate_metric_expression


@dataclass(frozen=True)
class NodeMetrics:
    node_id: str
    cpu_fraction: float
    ram_fraction: float
    flight_rows: int


@dataclass(frozen=True)
class ScaleAction:
    direction: str
    node_id: str | None = None


class ScalingPolicy:
    def __init__(
        self,
        settings: ScalingSettings,
        *,
        minimum_nodes: int,
        minimum_flights_per_node: int,
    ) -> None:
        self.settings = settings
        self.minimum_nodes = minimum_nodes
        self.minimum_flights_per_node = minimum_flights_per_node
        self._scale_up_since: float | None = None
        self._scale_down_since: dict[str, float] = {}
        self._last_action_at: float | None = None

    def observe(
        self,
        nodes: list[NodeMetrics],
        *,
        maximum_nodes: int,
        now: float,
        transaction_ms: float,
        average_transaction_ms: float | None = None,
    ) -> ScaleAction | None:
        if not nodes or self._cooling_down(now):
            return None

        average_cpu = sum(node.cpu_fraction for node in nodes) / len(nodes)
        maximum_ram = max(node.ram_fraction for node in nodes)
        average_transaction_ms = (
            transaction_ms if average_transaction_ms is None else average_transaction_ms
        )
        high_load = evaluate_metric_expression(
            self.settings.scale_up_rule,
            {
                "average_cpu": average_cpu,
                "maximum_ram": maximum_ram,
                "maximum_transaction_ms": transaction_ms,
                "average_transaction_ms": average_transaction_ms,
                "active_nodes": float(len(nodes)),
            },
        )
        if high_load and len(nodes) < maximum_nodes:
            if self._scale_up_since is None:
                self._scale_up_since = now
            if (now - self._scale_up_since) * 1000 >= self.settings.scale_up_after_ms:
                self._scale_up_since = None
                self._last_action_at = now
                return ScaleAction("up")
        else:
            self._scale_up_since = None

        if len(nodes) <= self.minimum_nodes:
            self._scale_down_since.clear()
            return None

        candidates = [
            node
            for node in nodes
            if node.flight_rows >= self.minimum_flights_per_node
            and evaluate_metric_expression(
                self.settings.scale_down_rule,
                {
                    "candidate_cpu": node.cpu_fraction,
                    "candidate_ram": node.ram_fraction,
                    "candidate_flights": float(node.flight_rows),
                    "average_cpu": average_cpu,
                    "maximum_ram": maximum_ram,
                    "maximum_transaction_ms": transaction_ms,
                    "average_transaction_ms": average_transaction_ms,
                    "active_nodes": float(len(nodes)),
                },
            )
        ]
        candidate_ids = {node.node_id for node in candidates}
        self._scale_down_since = {
            node_id: since
            for node_id, since in self._scale_down_since.items()
            if node_id in candidate_ids
        }
        for node in sorted(candidates, key=lambda item: (item.cpu_fraction, item.ram_fraction)):
            since = self._scale_down_since.setdefault(node.node_id, now)
            if (now - since) * 1000 >= self.settings.scale_down_after_ms:
                self._scale_down_since.clear()
                self._last_action_at = now
                return ScaleAction("down", node.node_id)
        return None

    def _cooling_down(self, now: float) -> bool:
        return (
            self._last_action_at is not None
            and (now - self._last_action_at) * 1000 < self.settings.cooldown_ms
        )
