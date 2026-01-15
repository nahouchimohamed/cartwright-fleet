"""Allocation strategies: which queued task goes to which idle robot."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol

from scipy.optimize import linear_sum_assignment

from cartwright.allocation.costs import INFEASIBLE, AllocationContext, RobotView, cost_matrix
from cartwright.tasks import Task


class AllocationStrategy(Protocol):
    name: str

    def assign(
        self, robots: Sequence[RobotView], tasks: Sequence[Task], ctx: AllocationContext
    ) -> dict[str, str]:
        """Map ``task id`` to the serial of the robot that should take it."""
        ...


def ordered_robots(robots: Sequence[RobotView]) -> list[RobotView]:
    return sorted(robots, key=lambda robot: robot.serial)


def ordered_tasks(tasks: Sequence[Task]) -> list[Task]:
    """Highest priority first, then oldest, then id, so inputs can arrive in any order."""
    return sorted(tasks, key=lambda task: (-task.priority, task.created_at_s, task.id))


class HungarianStrategy:
    """Minimum total cost over all pairs; as many feasible pairs as possible are assigned."""

    name = "hungarian"

    def assign(
        self, robots: Sequence[RobotView], tasks: Sequence[Task], ctx: AllocationContext
    ) -> dict[str, str]:
        robots, tasks = ordered_robots(robots), ordered_tasks(tasks)
        if not robots or not tasks:
            return {}
        costs = cost_matrix(robots, tasks, ctx)
        rows, cols = linear_sum_assignment(costs)
        return {
            tasks[row].id: robots[col].serial
            for row, col in zip(rows, cols, strict=True)
            if costs[row][col] < INFEASIBLE
        }
