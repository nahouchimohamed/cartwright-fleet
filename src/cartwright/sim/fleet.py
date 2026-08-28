"""Drives a manager and its simulated robots in lock-step, without sleeping."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from cartwright.allocation import Capabilities
from cartwright.fleet import FleetManager, Outbound
from cartwright.sim.faults import FaultPlan
from cartwright.sim.hub import InProcessHub
from cartwright.sim.robot import SimRobot


class SimFleet:
    """One :meth:`step` is one tick of the whole system.

    The manager ticks first and its messages are delivered, then every robot steps, and the
    states they publish are handed to the manager for its next tick. The clock is
    ``ticks * tick_s``, so a run never depends on wall time.
    """

    def __init__(
        self,
        manager: FleetManager,
        hub: InProcessHub | None = None,
        *,
        tick_s: float | None = None,
        faults: FaultPlan | None = None,
    ) -> None:
        self.manager = manager
        self.hub = hub or InProcessHub()
        self.faults = faults or FaultPlan()
        self.tick_s = tick_s if tick_s is not None else manager.settings.fleet.tick_s
        self.ticks = 0
        self.now_s = 0.0

    def add_robot(
        self,
        serial: str,
        node: str,
        *,
        capabilities: Capabilities | None = None,
        **options: Any,
    ) -> SimRobot:
        robot = self.hub.add(SimRobot(serial, self.manager.wh, node, **options))
        if capabilities is not None:
            self.manager.register_robot(serial, capabilities)
        return robot

    def place_obstacle(self, node: str) -> None:
        """Put something on ``node`` that the map does not show."""
        if not self.manager.wh.has_node(node):
            raise ValueError(f"unknown node {node!r}")
        self.hub.place_obstacle(node)

    def clear_obstacle(self, node: str) -> None:
        self.hub.clear_obstacle(node)

    def step(self) -> list[Outbound]:
        self.ticks += 1
        self.now_s = self.ticks * self.tick_s
        for fault in self.faults.due(self.ticks):
            self.hub.robot(fault.serial).inject(fault)
        sent = self.manager.tick(self.now_s)
        self.hub.deliver(sent, self.now_s)
        for uplink in self.hub.step(self.now_s):
            self.manager.on_message(uplink.serial, uplink.topic, uplink.payload, self.now_s)
        return sent

    def run(self, ticks: int, *, observe: Callable[[SimFleet], None] | None = None) -> None:
        for _ in range(ticks):
            self.step()
            if observe is not None:
                observe(self)

    def run_until(
        self,
        done: Callable[[], bool],
        *,
        max_ticks: int = 2000,
        observe: Callable[[SimFleet], None] | None = None,
    ) -> int:
        """Step until ``done()`` is true and return the ticks taken; raises if it takes too long."""
        start = self.ticks
        while not done():
            if self.ticks - start >= max_ticks:
                raise TimeoutError(f"not finished after {max_ticks} ticks")
            self.step()
            if observe is not None:
                observe(self)
        return self.ticks - start
