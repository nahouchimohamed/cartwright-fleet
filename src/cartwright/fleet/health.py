"""Noticing robots that have an order but are not getting anywhere.

A robot is making progress while it passes nodes or finishes actions of its order. When it does
neither for ``fleet.stuck_warning_s`` it is reported stuck, and again when it has been so for
``fleet.stuck_critical_s``. The event says why, as far as the manager can tell, so an operator
knows whether to look at the robot, at the aisle or at the robot in front of it.

Time spent waiting for a picker or paused by an operator does not count: somebody asked for
that. Everything else does, including a robot that stopped reporting.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from cartwright.events import RobotRecovered, RobotStuck
from cartwright.logging import get_logger, log_context
from cartwright.protocol.enums import ActionStatus, ErrorLevel, InstantActionType
from cartwright.tasks import Task

if TYPE_CHECKING:
    from cartwright.fleet.manager import FleetManager
    from cartwright.fleet.registry import RobotRecord

log = get_logger("fleet.health")

WARNING = "warning"
CRITICAL = "critical"

OFFLINE = "offline"
ERROR = "error"
OBSTACLE = "obstacle"
CLOSED_NODE = "closed_node"
BLOCKED = "blocked"
NO_PROGRESS = "no_progress"

INSTANT_TYPES = frozenset(item.value for item in InstantActionType)


@dataclass(frozen=True, slots=True)
class Stuck:
    """What is known about a robot that is not getting anywhere."""

    level: str
    reason: str
    since_s: float
    """When the robot last made progress."""
    detail: str | None = None


@dataclass(slots=True)
class _Watch:
    marker: tuple[object, ...] | None
    since_s: float
    stuck: Stuck | None = None


def progress_marker(record: RobotRecord) -> tuple[object, ...] | None:
    """Changes whenever the robot passes a node or finishes an action of its order.

    Instant actions do not count: the manager sends them to robots that stand still.
    """
    state = record.state
    if state is None:
        return None
    finished = sum(
        1
        for item in state.action_states
        if item.action_status is ActionStatus.FINISHED and item.action_type not in INSTANT_TYPES
    )
    return (state.order_id, state.last_node_sequence_id, finished)


class StuckWatch:
    """Publishes :class:`RobotStuck` and :class:`RobotRecovered` for the manager's robots."""

    def __init__(self, manager: FleetManager) -> None:
        self.manager = manager
        self._watches: dict[str, _Watch] = {}

    def stuck(self) -> dict[str, Stuck]:
        """The robots that are stuck now, by serial."""
        return {
            serial: watch.stuck
            for serial, watch in self._watches.items()
            if watch.stuck is not None
        }

    def check(self) -> None:
        manager = self.manager
        fleet = manager.settings.fleet
        working: set[str] = set()
        for record in manager.registry.records():
            task = manager.task_of(record.serial)
            if task is None:
                continue
            serial = record.serial
            working.add(serial)
            marker = progress_marker(record)
            watch = self._watches.get(serial)
            if watch is None or watch.marker != marker or self._excused(record, task):
                self._close(serial)
                self._watches[serial] = _Watch(marker, manager.now_s)
                continue
            waited = manager.now_s - watch.since_s
            if waited >= fleet.stuck_critical_s:
                level = CRITICAL
            elif waited >= fleet.stuck_warning_s:
                level = WARNING
            else:
                continue
            if watch.stuck is None or watch.stuck.level != level:
                self._raise(record, task, watch, level)
        for serial in [serial for serial in self._watches if serial not in working]:
            self._close(serial)
            del self._watches[serial]

    def _excused(self, record: RobotRecord, task: Task) -> bool:
        """The robot waits because someone asked it to."""
        if record.state is not None and record.state.paused:
            return True
        return self.manager.awaiting_confirmation(task.id) is not None

    def _raise(self, record: RobotRecord, task: Task, watch: _Watch, level: str) -> None:
        manager = self.manager
        reason, detail = self._reason(record)
        watch.stuck = Stuck(level, reason, watch.since_s, detail)
        stuck_s = manager.now_s - watch.since_s
        with log_context(robot=record.serial, task=task.id):
            say = log.error if level == CRITICAL else log.warning
            say("robot is stuck (%s) for %.0f s: %s", level, stuck_s, detail or reason)
        manager.bus.publish(
            RobotStuck(
                at_s=manager.now_s,
                serial=record.serial,
                task_id=task.id,
                level=level,
                reason=reason,
                stuck_s=stuck_s,
                node=record.node,
                detail=detail,
            )
        )

    def _close(self, serial: str) -> None:
        watch = self._watches.get(serial)
        if watch is None or watch.stuck is None:
            return
        stuck_s = self.manager.now_s - watch.stuck.since_s
        watch.stuck = None
        with log_context(robot=serial):
            log.info("robot is moving again after %.0f s", stuck_s)
        self.manager.bus.publish(
            RobotRecovered(at_s=self.manager.now_s, serial=serial, stuck_s=stuck_s)
        )

    def _reason(self, record: RobotRecord) -> tuple[str, str | None]:
        """Why the robot is not moving, from what it and traffic control say right now."""
        if not record.online or record.state is None:
            return OFFLINE, None
        errors = record.state.errors
        fatal = next((e for e in errors if e.error_level is ErrorLevel.FATAL), None)
        if fatal is not None:
            return ERROR, fatal.error_description or fatal.error_type
        obstacle = next((e for e in errors if e.error_type.lower().startswith("obstacle")), None)
        if obstacle is not None:
            return OBSTACLE, obstacle.error_description or obstacle.error_type
        traffic = self.manager.traffic
        if traffic.has_robot(record.serial):
            closed = traffic.shut_in_front(record.serial)
            if closed is None:
                closed = next(
                    (n for n in traffic.remaining(record.serial) if n in traffic.closed), None
                )
            if closed is not None:
                return CLOSED_NODE, closed
            other = traffic.blocked_by(record.serial)
            if other is not None:
                return BLOCKED, other
        warning = next((e for e in errors if e.error_level is ErrorLevel.WARNING), None)
        return NO_PROGRESS, warning.error_description or warning.error_type if warning else None
