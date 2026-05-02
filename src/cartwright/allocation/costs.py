"""Cost of giving a task to a robot.

``cost = route length (robot to first stop, then the stops) + 3 * (9 - priority)``. Pairs the
robot cannot serve are infeasible and cost ``INFEASIBLE``.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace

from cartwright.allocation.capabilities import Capabilities, mismatch
from cartwright.map import Warehouse
from cartwright.routing import DistanceFieldCache
from cartwright.tasks import Task, TaskKind

INFEASIBLE = 1e6
PRIORITY_WEIGHT = 3


@dataclass(frozen=True, slots=True)
class RobotView:
    """What the allocator needs to know about an idle robot."""

    serial: str
    node: str
    battery: float
    capabilities: Capabilities = field(default_factory=Capabilities)
    automatic: bool = True
    fatal_error: bool = False


@dataclass(slots=True)
class AllocationContext:
    wh: Warehouse
    distances: DistanceFieldCache
    min_task_battery: float = 0.2
    drain_per_node: float = 0.002
    blocked: frozenset[str] = frozenset()

    @classmethod
    def for_warehouse(cls, wh: Warehouse, **settings: float) -> AllocationContext:
        return cls(wh, DistanceFieldCache(wh), **settings)

    def distance(self, a: str, b: str) -> int | None:
        return self.distances.distance(a, b, self.blocked)

    def stop_nodes(self, task: Task) -> list[str]:
        return [self.wh.resolve(stop.location) for stop in task.stops]


def task_distance(task: Task, start: str, ctx: AllocationContext) -> int | None:
    """Moves needed to drive from ``start`` through every stop, ``None`` if one is unreachable."""
    total = 0
    here = start
    for node in ctx.stop_nodes(task):
        leg = ctx.distance(here, node)
        if leg is None:
            return None
        total += leg
        here = node
    return total


def infeasibility(robot: RobotView, task: Task, ctx: AllocationContext) -> str | None:
    """Why ``robot`` cannot take ``task`` right now, or ``None`` when it can."""
    if not robot.automatic:
        return "robot is not in AUTOMATIC mode"
    if robot.fatal_error:
        return "robot reports a fatal error"
    reason = mismatch(robot.capabilities, task.requirements)
    if reason is not None:
        return reason
    length = task_distance(task, robot.node, ctx)
    if length is None:
        return "a stop is unreachable"
    reserve = 0.0 if task.kind is TaskKind.CHARGE else ctx.min_task_battery
    needed = reserve + length * ctx.drain_per_node
    if robot.battery < needed:
        return f"battery {robot.battery:.2f} is below the {needed:.2f} the task needs"
    return None


def short_of_battery(
    robot: RobotView, task: Task, ctx: AllocationContext, *, charged: float = 1.0
) -> bool:
    """True when ``task`` is out of reach only for want of charge: a ``charged`` one would do."""
    if infeasibility(robot, task, ctx) is None:
        return False
    return infeasibility(replace(robot, battery=charged), task, ctx) is None


def pair_cost(robot: RobotView, task: Task, ctx: AllocationContext) -> float:
    if infeasibility(robot, task, ctx) is not None:
        return INFEASIBLE
    length = task_distance(task, robot.node, ctx)
    assert length is not None
    return float(length + PRIORITY_WEIGHT * (9 - task.priority))


def cost_matrix(
    robots: Sequence[RobotView], tasks: Sequence[Task], ctx: AllocationContext
) -> list[list[float]]:
    """Rows are tasks and columns are robots, in the order given."""
    return [[pair_cost(robot, task, ctx) for robot in robots] for task in tasks]
