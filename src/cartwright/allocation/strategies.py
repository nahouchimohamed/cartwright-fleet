"""Allocation strategies: which queued task goes to which idle robot."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Protocol

from scipy.optimize import linear_sum_assignment

from cartwright.allocation.auction import solve_assignment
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


class GreedyStrategy:
    """Tasks in priority order, each to the nearest feasible robot that is still free."""

    name = "greedy"

    def assign(
        self, robots: Sequence[RobotView], tasks: Sequence[Task], ctx: AllocationContext
    ) -> dict[str, str]:
        robots, tasks = ordered_robots(robots), ordered_tasks(tasks)
        costs = cost_matrix(robots, tasks, ctx)
        free = set(range(len(robots)))
        assignment: dict[str, str] = {}
        for row, task in enumerate(tasks):
            options = [
                (costs[row][col], col) for col in sorted(free) if costs[row][col] < INFEASIBLE
            ]
            if not options:
                continue
            _, col = min(options)
            assignment[task.id] = robots[col].serial
            free.discard(col)
        return assignment


class AuctionStrategy:
    """Auction algorithm on the cost matrix: Hungarian's optimum without a global solver.

    The matrix is padded to a square with idle rows or columns. Pairs a robot cannot serve cost
    more than any complete assignment of feasible pairs, so as many tasks as possible are served
    before cost is minimised, and unservable pairs are dropped from the result.
    """

    name = "auction"

    def assign(
        self, robots: Sequence[RobotView], tasks: Sequence[Task], ctx: AllocationContext
    ) -> dict[str, str]:
        robots, tasks = ordered_robots(robots), ordered_tasks(tasks)
        if not robots or not tasks:
            return {}
        costs = cost_matrix(robots, tasks, ctx)
        feasible = [cost for row in costs for cost in row if cost < INFEASIBLE]
        if not feasible:
            return {}
        size = max(len(robots), len(tasks))
        penalty = (max(feasible) + 1) * (size + 1)
        benefit = [[0.0] * size for _ in range(size)]
        for row in range(len(tasks)):
            for col in range(len(robots)):
                cost = costs[row][col]
                benefit[row][col] = -(cost if cost < INFEASIBLE else penalty)
        columns = solve_assignment(benefit)
        return {
            tasks[row].id: robots[col].serial
            for row, col in enumerate(columns[: len(tasks)])
            if col < len(robots) and costs[row][col] < INFEASIBLE
        }


class UnknownStrategy(ValueError):
    pass


STRATEGIES: dict[str, Callable[[], AllocationStrategy]] = {
    HungarianStrategy.name: HungarianStrategy,
    GreedyStrategy.name: GreedyStrategy,
    AuctionStrategy.name: AuctionStrategy,
}


def strategy_names() -> list[str]:
    return sorted(STRATEGIES)


def get_strategy(name: str) -> AllocationStrategy:
    try:
        return STRATEGIES[name]()
    except KeyError:
        raise UnknownStrategy(
            f"unknown allocation strategy {name!r}; choose one of {', '.join(strategy_names())}"
        ) from None
