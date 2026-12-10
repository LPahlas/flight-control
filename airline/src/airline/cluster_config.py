from __future__ import annotations

import ast
import os
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any


CONFIG_PATH = Path(
    os.environ.get(
        "AIRLINE_CLUSTER_CONFIG",
        str(Path(__file__).resolve().parents[2] / "cluster.toml"),
    )
)


@dataclass(frozen=True)
class CatalogSettings:
    mode: str
    pool_slots: int
    minimum_nodes: int
    automatic_minimum_nodes: int
    maximum_nodes: int
    node_memory_mib: int
    host_reserve_mib: int
    minimum_flights_per_node: int
    years: tuple[int, ...]


@dataclass(frozen=True)
class ScalingSettings:
    sample_interval_ms: int
    scale_up_after_ms: int
    scale_down_after_ms: int
    cutover_budget_per_node_ms: int
    cooldown_ms: int
    scale_up_rule: str
    scale_down_rule: str


@dataclass(frozen=True)
class ReplicationSettings:
    mode: str


@dataclass(frozen=True)
class ClusterSettings:
    catalog: CatalogSettings
    scaling: ScalingSettings
    replication: ReplicationSettings


def load_settings(path: Path = CONFIG_PATH) -> ClusterSettings:
    with path.open("rb") as file:
        raw = tomllib.load(file)
    cat = raw["catalog"]
    scaling = raw["scaling"]
    replication = raw["replication"]
    settings = ClusterSettings(
        catalog=CatalogSettings(
            mode=str(cat["mode"]),
            pool_slots=int(cat["pool_slots"]),
            minimum_nodes=int(cat["minimum_nodes"]),
            automatic_minimum_nodes=int(cat["automatic_minimum_nodes"]),
            maximum_nodes=int(cat["maximum_nodes"]),
            node_memory_mib=int(cat["node_memory_mib"]),
            host_reserve_mib=int(cat["host_reserve_mib"]),
            minimum_flights_per_node=int(cat["minimum_flights_per_node"]),
            years=tuple(int(year) for year in cat["years"]),
        ),
        scaling=ScalingSettings(
            sample_interval_ms=int(scaling["sample_interval_ms"]),
            scale_up_after_ms=int(scaling["scale_up_after_ms"]),
            scale_down_after_ms=int(scaling["scale_down_after_ms"]),
            cutover_budget_per_node_ms=int(scaling["cutover_budget_per_node_ms"]),
            cooldown_ms=int(scaling["cooldown_ms"]),
            scale_up_rule=str(scaling["scale_up_rule"]),
            scale_down_rule=str(scaling["scale_down_rule"]),
        ),
        replication=ReplicationSettings(
            mode=str(replication["mode"]),
        ),
    )
    validate_settings(settings)
    return settings


def validate_settings(settings: ClusterSettings) -> None:
    cat = settings.catalog
    scaling = settings.scaling
    if cat.mode not in {"one_node", "two_nodes", "automatic"}:
        raise ValueError("catalog.mode must be one_node, two_nodes, or automatic")
    if not (
        1 <= cat.minimum_nodes <= cat.automatic_minimum_nodes
        <= cat.maximum_nodes <= cat.pool_slots
    ):
        raise ValueError("catalog node bounds must fit the configured predeclared pool")
    if cat.node_memory_mib < 1 or cat.host_reserve_mib < 0:
        raise ValueError("catalog memory settings must be non-negative")
    if cat.minimum_flights_per_node < 200:
        raise ValueError("each catalog node must be sized for at least 200 flights")
    if not cat.years or any(year < 2027 for year in cat.years):
        raise ValueError("catalog.years must include 2027 and may include later years")
    if settings.replication.mode not in {"synchronous", "asynchronous"}:
        raise ValueError("replication.mode must be synchronous or asynchronous")
    if min(
        scaling.sample_interval_ms,
        scaling.scale_up_after_ms,
        scaling.scale_down_after_ms,
        scaling.cutover_budget_per_node_ms,
    ) < 1 or scaling.cooldown_ms < 0:
        raise ValueError("scaling durations must be positive (cooldown may be zero)")
    for expression in (scaling.scale_up_rule, scaling.scale_down_rule):
        validate_metric_expression(expression)


_ALLOWED_EXPRESSION_NODES = (
    ast.Expression,
    ast.BoolOp,
    ast.And,
    ast.Or,
    ast.UnaryOp,
    ast.Not,
    ast.UAdd,
    ast.USub,
    ast.BinOp,
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.Mod,
    ast.Compare,
    ast.Eq,
    ast.NotEq,
    ast.Lt,
    ast.LtE,
    ast.Gt,
    ast.GtE,
    ast.Name,
    ast.Load,
    ast.Constant,
)


def validate_metric_expression(expression: str) -> None:
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as exc:
        raise ValueError(f"invalid metric expression: {exc.msg}") from exc
    if any(not isinstance(node, _ALLOWED_EXPRESSION_NODES) for node in ast.walk(tree)):
        raise ValueError("metric expression contains an unsupported operation")
    if any(
        isinstance(node, ast.Constant) and not isinstance(node.value, (int, float, bool))
        for node in ast.walk(tree)
    ):
        raise ValueError("metric expression constants must be numbers or booleans")


def evaluate_metric_expression(expression: str, metrics: dict[str, float]) -> bool:
    validate_metric_expression(expression)
    tree = ast.parse(expression, mode="eval")
    names = {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)}
    missing = names.difference(metrics)
    if missing:
        raise ValueError(f"missing metrics in expression: {', '.join(sorted(missing))}")
    return bool(_eval_node(tree, metrics))


def memory_limited_node_count(
    docker_host_memory_mib: int,
    settings: CatalogSettings,
) -> int:
    usable = docker_host_memory_mib - settings.host_reserve_mib
    memory_slots = max(0, usable // settings.node_memory_mib)
    return min(settings.pool_slots, settings.maximum_nodes, memory_slots)


def selected_node_count(settings: CatalogSettings, *, available_node_slots: int | None = None) -> int:
    if settings.mode == "one_node":
        count = 1
    elif settings.mode == "two_nodes":
        count = 2
    else:
        count = settings.automatic_minimum_nodes
    if not settings.minimum_nodes <= count <= settings.maximum_nodes:
        raise ValueError("selected catalog node count is outside configured bounds")
    if available_node_slots is not None and count > available_node_slots:
        raise ValueError("Docker host memory does not satisfy the catalog node floor")
    return count


def _eval_node(node: ast.AST, metrics: dict[str, float]) -> Any:
    if isinstance(node, ast.Expression):
        return _eval_node(node.body, metrics)
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.Name):
        return metrics[node.id]
    if isinstance(node, ast.BoolOp):
        values = [_eval_node(value, metrics) for value in node.values]
        return all(values) if isinstance(node.op, ast.And) else any(values)
    if isinstance(node, ast.UnaryOp):
        value = _eval_node(node.operand, metrics)
        if isinstance(node.op, ast.Not):
            return not value
        return value if isinstance(node.op, ast.UAdd) else -value
    if isinstance(node, ast.BinOp):
        left, right = _eval_node(node.left, metrics), _eval_node(node.right, metrics)
        if isinstance(node.op, ast.Add):
            return left + right
        if isinstance(node.op, ast.Sub):
            return left - right
        if isinstance(node.op, ast.Mult):
            return left * right
        if isinstance(node.op, ast.Div):
            return left / right
        return left % right
    if isinstance(node, ast.Compare):
        left = _eval_node(node.left, metrics)
        for operator, comparator in zip(node.ops, node.comparators):
            right = _eval_node(comparator, metrics)
            if isinstance(operator, ast.Eq):
                matched = left == right
            elif isinstance(operator, ast.NotEq):
                matched = left != right
            elif isinstance(operator, ast.Lt):
                matched = left < right
            elif isinstance(operator, ast.LtE):
                matched = left <= right
            elif isinstance(operator, ast.Gt):
                matched = left > right
            else:
                matched = left >= right
            if not matched:
                return False
            left = right
        return True
    raise ValueError(f"unsupported metric expression element: {type(node).__name__}")
