"""Fleet core: robot registry, order building and the dispatch loop."""

from cartwright.fleet.health import Stuck, StuckWatch
from cartwright.fleet.manager import (
    ClaimRejected,
    DuplicateTask,
    FleetManager,
    NotAwaitingConfirmation,
    RestoreSummary,
    TaskFinished,
    TaskRejected,
    UnknownTask,
)
from cartwright.fleet.orders import (
    OrderBuilder,
    OrderBuildError,
    actions_by_index,
    node_action,
    per_stop_actions,
    stop_actions,
)
from cartwright.fleet.outbound import Outbound
from cartwright.fleet.policies import IdlePolicy
from cartwright.fleet.quarantine import Quarantine, QuarantineBook
from cartwright.fleet.registry import RobotRecord, RobotRegistry, StateUpdate, UnknownRobot

__all__ = [
    "ClaimRejected",
    "DuplicateTask",
    "FleetManager",
    "IdlePolicy",
    "NotAwaitingConfirmation",
    "OrderBuildError",
    "OrderBuilder",
    "Outbound",
    "Quarantine",
    "QuarantineBook",
    "RestoreSummary",
    "RobotRecord",
    "RobotRegistry",
    "StateUpdate",
    "Stuck",
    "StuckWatch",
    "TaskFinished",
    "TaskRejected",
    "UnknownRobot",
    "UnknownTask",
    "actions_by_index",
    "node_action",
    "per_stop_actions",
    "stop_actions",
]
