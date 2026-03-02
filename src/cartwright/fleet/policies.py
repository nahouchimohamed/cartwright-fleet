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

from cartwright.logging import get_logger, log_context
from cartwright.protocol.enums import ActionStatus, InstantActionType
from cartwright.tasks import Task

if TYPE_CHECKING:
    from cartwright.fleet.manager import FleetManager
    from cartwright.fleet.registry import RobotRecord

log = get_logger("fleet.policy")

CHARGE_PRIORITY = 7
PARK_PRIORITY = 0
RETRY_AFTER_S = 30.0


@dataclass(slots=True)
class ChargeSession:
    """A robot that was told to charge, until it has stopped."""

    instant_id: str
    seen: bool = False
    """The robot has reported ``charging`` at least once."""
    stopping: bool = False


class IdlePolicy:
    def __init__(self, manager: FleetManager) -> None:
        self.manager = manager
        self.sessions: dict[str, ChargeSession] = {}
        self._retry_at: dict[str, float] = {}

    def holds(self, serial: str) -> bool:
        """True while ``serial`` is charging and must not be given other work."""
        return serial in self.sessions

    # -- charging -----------------------------------------------------------------------------

    def start_charging(self, serial: str) -> None:
        """Tell a robot standing on a charger to charge."""
        instant_id = self.manager.send_instant(serial, InstantActionType.START_CHARGING)
        self.sessions[serial] = ChargeSession(instant_id)

    def supervise_charging(self) -> None:
        """Stop robots that charged enough and forget the ones that have finished."""
        resume = self.manager.settings.battery.resume
        for serial in sorted(self.sessions):
            record = self.manager.registry.get(serial)
            if record is None or record.state is None:
                continue
            session = self.sessions[serial]
            with log_context(robot=serial):
                if self._refused(record, session):
                    del self.sessions[serial]
                    self._retry_at[serial] = self.manager.now_s + RETRY_AFTER_S
                elif record.charging:
                    session.seen = True
                    if (record.battery or 0.0) >= resume and not session.stopping:
                        session.stopping = True
                        self.manager.send_instant(serial, InstantActionType.STOP_CHARGING)
                        log.info("charged to %.0f%%", (record.battery or 0.0) * 100)
                elif session.seen:
                    del self.sessions[serial]

    @staticmethod
    def _refused(record: RobotRecord, session: ChargeSession) -> bool:
        assert record.state is not None
        for item in record.state.action_states:
            if item.action_id == session.instant_id and item.action_status is ActionStatus.FAILED:
                log.error("robot refused to charge: %s", item.result_description)
                return True
        return False

    def send_low_robots_to_charge(self) -> None:
        battery = self.manager.settings.battery
        chargers = {s.node for s in self.manager.wh.stations_of("charger")}
        for record in self.manager.idle_robots():
            level = record.battery
            if level is None or level >= battery.low or record.charging:
                continue
            if self._retry_at.get(record.serial, 0.0) > self.manager.now_s:
                continue
            with log_context(robot=record.serial):
                if record.node in chargers:
                    log.info("battery at %.0f%%, charging in place", level * 100)
                    self.start_charging(record.serial)
                    continue
                charger = self.nearest_free(record, "charger")
                if charger is None:
                    continue
                log.info("battery at %.0f%%, sending to %s", level * 100, charger)
                task = Task.charge(charger, priority=CHARGE_PRIORITY, auto=True)
                self.manager.start_task(task, record.serial)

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
