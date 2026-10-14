"""What a robot does when it has no task: charge when the battery is low, otherwise stand by.

The policy runs inside the manager's tick. Charging takes three steps: a CHARGE task drives the
robot to a free charger, ``startCharging`` goes out when it gets there, and ``stopCharging``
once the battery reaches ``battery.resume``. Robots with nothing to do are parked on a free
standby cell so they stay out of the aisles. Both kinds of trip are ordinary tasks, flagged
``auto``, so traffic control and the event stream treat them like any other work.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from cartwright.allocation import short_of_battery
from cartwright.logging import get_logger, log_context
from cartwright.protocol.enums import ActionStatus, InstantActionType
from cartwright.tasks import Task, TaskState

if TYPE_CHECKING:
    from cartwright.fleet.manager import FleetManager
    from cartwright.fleet.registry import RobotRecord

log = get_logger("fleet.policy")

CHARGE_PRIORITY = 7
PARK_PRIORITY = 0
RETRY_AFTER_S = 30.0
YIELD_AFTER_TICKS = 3
"""An idle robot makes room once another has waited behind it this many steps."""
FULL = 0.98
"""A robot that charges because queued work does not fit its battery charges up to this."""


@dataclass(slots=True)
class ChargeSession:
    """A robot that was told to charge, until it has stopped."""

    instant_id: str
    target: float
    """Charging stops once the battery reaches this level."""
    sent_at_s: float
    """When ``startCharging``, or later ``stopCharging``, was last sent."""
    seen: bool = False
    """The robot has reported ``charging`` at least once."""
    stopping: bool = False


class IdlePolicy:
    def __init__(self, manager: FleetManager) -> None:
        self.manager = manager
        self.sessions: dict[str, ChargeSession] = {}
        self._retry_at: dict[str, float] = {}
        self._topping_up: set[str] = set()
        """Robots sent to charge because queued work did not fit their battery."""

    def holds(self, serial: str) -> bool:
        """True while ``serial`` is charging and must not be given other work."""
        return serial in self.sessions

    # -- charging -----------------------------------------------------------------------------

    def start_charging(self, serial: str) -> None:
        """Tell a robot standing on a charger to charge."""
        instant_id = self.manager.send_instant(serial, InstantActionType.START_CHARGING)
        target = FULL if serial in self._topping_up else self.manager.settings.battery.resume
        self.sessions[serial] = ChargeSession(instant_id, target, self.manager.now_s)

    def supervise_charging(self) -> None:
        """Stop robots that charged enough and forget the ones that have finished.

        Both ``startCharging`` and ``stopCharging`` can get lost on the way. A robot that does not
        answer one is asked again, or it would sit on its charger with a flat battery, or keep
        charging well past the level it was meant to stop at.
        """
        for serial in sorted(self.sessions):
            record = self.manager.registry.get(serial)
            if record is None or record.state is None:
                continue
            session = self.sessions[serial]
            with log_context(robot=serial):
                if self._refused(record, session):
                    self._give_up(serial)
                elif record.charging:
                    session.seen = True
                    self._stop_when_full(serial, record, session)
                elif session.seen:
                    self._end(serial)
                elif record.online and self.manager.overdue(serial, session.sent_at_s):
                    self._ask_to_start_again(serial, record, session)

    def _stop_when_full(self, serial: str, record: RobotRecord, session: ChargeSession) -> None:
        if not session.stopping:
            if (record.battery or 0.0) < session.target:
                return
            log.info("charged to %.0f%%", (record.battery or 0.0) * 100)
            session.stopping = True
        elif not (record.online and self.manager.overdue(serial, session.sent_at_s)):
            return
        else:
            log.warning("robot is still charging, asking it to stop again")
        self.manager.send_instant(serial, InstantActionType.STOP_CHARGING)
        session.sent_at_s = self.manager.now_s

    def _ask_to_start_again(self, serial: str, record: RobotRecord, session: ChargeSession) -> None:
        assert record.state is not None
        answers = {item.action_id: item.action_status for item in record.state.action_states}
        answer = answers.get(session.instant_id)
        if answer is None:
            log.warning("robot has not started charging, asking again")
            session.instant_id = self.manager.send_instant(serial, InstantActionType.START_CHARGING)
            session.sent_at_s = self.manager.now_s
        elif answer is ActionStatus.FINISHED:
            log.warning("robot took the charge order but is not charging")
            self._give_up(serial)

    def _give_up(self, serial: str) -> None:
        self._end(serial)
        self._retry_at[serial] = self.manager.now_s + RETRY_AFTER_S

    def _end(self, serial: str) -> None:
        del self.sessions[serial]
        self._topping_up.discard(serial)

    @staticmethod
    def _refused(record: RobotRecord, session: ChargeSession) -> bool:
        assert record.state is not None
        for item in record.state.action_states:
            if item.action_id == session.instant_id and item.action_status is ActionStatus.FAILED:
                log.error("robot refused to charge: %s", item.result_description)
                return True
        return False

    def send_low_robots_to_charge(self) -> None:
        """Charge idle robots below ``battery.low``, and those that queued work does not fit.

        A battery between the two limits would otherwise be stuck: not low enough to charge, not
        full enough for the long pick lists waiting in the queue.
        """
        battery = self.manager.settings.battery
        chargers = {s.node for s in self.manager.wh.stations_of("charger")}
        queued: list[Task] | None = None
        for record in self.manager.idle_robots():
            level = record.battery
            if level is None or record.charging:
                continue
            starved = False
            if level >= battery.low:
                if level >= FULL:
                    continue
                queued = self._waiting_work() if queued is None else queued
                starved = self._starved(record, queued)
                if not starved:
                    continue
            if self._retry_at.get(record.serial, 0.0) > self.manager.now_s:
                continue
            with log_context(robot=record.serial):
                if starved:
                    self._topping_up.add(record.serial)
                if record.node in chargers:
                    log.info("battery at %.0f%%, charging in place", level * 100)
                    self.start_charging(record.serial)
                    continue
                charger = self.nearest_free(record, "charger")
                if charger is None:
                    self._topping_up.discard(record.serial)
                    continue
                log.info("battery at %.0f%%, sending to %s", level * 100, charger)
                task = Task.charge(charger, priority=CHARGE_PRIORITY, auto=True)
                self.manager.start_task(task, record.serial)

    def _waiting_work(self) -> list[Task]:
        """The queued tasks the allocator would look at next, in its order."""
        manager = self.manager
        if manager.settings.fleet.dispatch != "auto":
            return []
        queued = sorted(
            manager.tasks(TaskState.QUEUED), key=lambda t: (-t.priority, t.created_at_s, t.id)
        )
        return queued[: manager.settings.fleet.allocation_window]

    def _starved(self, record: RobotRecord, queued: list[Task]) -> bool:
        view = record.view()
        ctx = self.manager.ctx
        return any(short_of_battery(view, task, ctx, charged=FULL) for task in queued)

    # -- parking ------------------------------------------------------------------------------

    def park_idle_robots(self) -> None:
        """Move robots that are still without work off the aisles."""
        standby = {s.node for s in self.manager.wh.stations_of("standby")}
        for record in self.manager.idle_robots():
            if record.node in standby:
                continue
            target = self.nearest_free(record, "standby")
            if target is None:
                continue
            with log_context(robot=record.serial):
                log.info("parking at %s", target)
                task = Task.park(target, priority=PARK_PRIORITY, auto=True)
                self.manager.start_task(task, record.serial)

    def make_room(self) -> None:
        """Move an idle robot off the node another robot is waiting for.

        Parking sends idle robots to standby cells, but when there are none free they stay where
        they finished, maybe on the dock the next robot has to reach. They step into the nearest
        free node that no route and no station needs.
        """
        manager = self.manager
        traffic = manager.traffic
        behind: set[str | None] = set()
        for serial in traffic.robots():
            needed = traffic.waiting_for(serial)
            if needed is not None and traffic.wait_ticks(serial) >= YIELD_AFTER_TICKS:
                behind.add(traffic.holder(needed))
        idle = manager.idle_robots()
        resting = {record.serial for record in idle}
        helpers: set[str] = set()
        started: set[str] = set()
        for record in idle:
            if record.serial not in behind:
                continue
            if self._step_aside(record):
                started.add(record.serial)
            else:
                helpers.update(traffic.clearing_robots(record.serial, resting))
        for record in idle:
            if record.serial in helpers and record.serial not in started:
                self._step_aside(record)

    def _step_aside(self, record: RobotRecord) -> bool:
        """Send an idle robot to the nearest bay. False when there is none within reach."""
        path = self.manager.traffic.find_bay(record.serial)
        if path is None:
            return False
        with log_context(robot=record.serial):
            log.info("making room at %s", path[-1])
            self.manager.start_task(
                Task.park(path[-1], priority=PARK_PRIORITY, auto=True), record.serial
            )
        return True

    # -- stations -----------------------------------------------------------------------------

    def nearest_free(self, record: RobotRecord, kind: str) -> str | None:
        """The station of ``kind`` closest by route that nobody stands on or is heading to."""
        manager = self.manager
        assert record.node is not None
        heading = manager.destinations()
        best: tuple[int, str] | None = None
        for station in manager.wh.stations_of(kind):
            if station.node in heading or manager.traffic.holder(station.node) is not None:
                continue
            distance = manager.ctx.distance(record.node, station.node)
            if distance is None:
                continue
            if best is None or (distance, station.name) < best:
                best = (distance, station.name)
        return best[1] if best else None
