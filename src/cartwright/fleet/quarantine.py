"""Taking robots out of service: after repeated fatal errors, or when an operator says so.

A robot that reports fatal error after fatal error is better left alone than given another
task it will not finish. Each time a robot starts reporting a fatal error counts once, however
long the error lasts. ``fleet.quarantine_after`` of them within ``fleet.quarantine_window_s``
quarantine the robot: it is given no new work, not even a trip to the charger or a standby
cell, until someone releases it. An order it already holds is left alone.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from typing import TYPE_CHECKING

from cartwright.events import RobotQuarantined, RobotReleased
from cartwright.logging import get_logger, log_context

if TYPE_CHECKING:
    from cartwright.fleet.manager import FleetManager

log = get_logger("fleet.quarantine")

FAULTS = "faults"
OPERATOR = "operator"


@dataclass(frozen=True, slots=True)
class Quarantine:
    since_s: float
    reason: str
    """``faults`` or ``operator``."""
    faults: int = 0
    """The fatal errors that were counted, for ``faults``."""


class QuarantineBook:
    """The robots that are out of service, and the fatal errors that may put more there."""

    def __init__(self, manager: FleetManager) -> None:
        self.manager = manager
        self._held: dict[str, Quarantine] = {}
        self._faulted: dict[str, bool] = {}
        self._episodes: dict[str, deque[float]] = {}

    def __contains__(self, serial: object) -> bool:
        return serial in self._held

    def get(self, serial: str) -> Quarantine | None:
        return self._held.get(serial)

    def held(self) -> dict[str, Quarantine]:
        """Every quarantined robot, by serial."""
        return dict(self._held)

    def check(self) -> None:
        """Count the fatal errors robots started to report since the last tick."""
        manager = self.manager
        fleet = manager.settings.fleet
        for record in manager.registry.records():
            if record.state is None:
                continue
            serial = record.serial
            faulted = record.fatal_error
            started = faulted and not self._faulted.get(serial, False)
            self._faulted[serial] = faulted
            if not started:
                continue
            episodes = self._episodes.setdefault(serial, deque())
            episodes.append(manager.now_s)
            while manager.now_s - episodes[0] > fleet.quarantine_window_s:
                episodes.popleft()
            if fleet.quarantine_after and len(episodes) >= fleet.quarantine_after:
                self.hold(serial, FAULTS, faults=len(episodes))

    def hold(self, serial: str, reason: str, *, faults: int = 0) -> Quarantine:
        """Take ``serial`` out of service. A robot that already is stays as it is."""
        known = self._held.get(serial)
        if known is not None:
            return known
        now = self.manager.now_s
        quarantine = Quarantine(since_s=now, reason=reason, faults=faults)
        self._held[serial] = quarantine
        with log_context(robot=serial):
            log.warning("robot taken out of service (%s)", reason)
        self.manager.bus.publish(
            RobotQuarantined(at_s=now, serial=serial, reason=reason, faults=faults)
        )
        return quarantine

    def release(self, serial: str) -> bool:
        """Let ``serial`` take work again. False when it was not quarantined."""
        quarantine = self._held.pop(serial, None)
        if quarantine is None:
            return False
        self._episodes.pop(serial, None)
        now = self.manager.now_s
        with log_context(robot=serial):
            log.info("robot released after %.0f s", now - quarantine.since_s)
        self.manager.bus.publish(
            RobotReleased(at_s=now, serial=serial, quarantined_s=now - quarantine.since_s)
        )
        return True
