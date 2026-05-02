"""Assigning queued tasks to robots."""

from cartwright.allocation.capabilities import Capabilities, mismatch, satisfies
from cartwright.allocation.costs import (
    INFEASIBLE,
    AllocationContext,
    RobotView,
    cost_matrix,
    infeasibility,
    pair_cost,
    short_of_battery,
    task_distance,
)
from cartwright.allocation.strategies import (
    AllocationStrategy,
    AuctionStrategy,
    GreedyStrategy,
    HungarianStrategy,
    UnknownStrategy,
    get_strategy,
    strategy_names,
)

__all__ = [
    "INFEASIBLE",
    "AllocationContext",
    "AllocationStrategy",
    "AuctionStrategy",
    "Capabilities",
    "GreedyStrategy",
    "HungarianStrategy",
    "RobotView",
    "UnknownStrategy",
    "cost_matrix",
    "get_strategy",
    "infeasibility",
    "mismatch",
    "pair_cost",
    "satisfies",
    "short_of_battery",
    "strategy_names",
    "task_distance",
]
