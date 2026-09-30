"""In-process transport between the manager and simulated robots."""

from __future__ import annotations

from collections.abc import Iterable

from cartwright.fleet.outbound import Outbound
from cartwright.sim.robot import SimRobot, Uplink


class InProcessHub:
    """Delivers manager messages straight to robots and gathers what the robots publish.

    Delivery is immediate and lossless. Robots are always visited in serial order, so a run is
    reproducible.
    """

    def __init__(self) -> None:
        self._robots: dict[str, SimRobot] = {}
        self.dropped = 0
        self.obstacles: set[str] = set()
        """Nodes something lies on; every robot of the hub sees the same set."""

    def add(self, robot: SimRobot) -> SimRobot:
        if robot.serial in self._robots:
            raise ValueError(f"robot {robot.serial} is already connected")
        self._robots[robot.serial] = robot
        robot.obstacles = self.obstacles
        return robot

    def place_obstacle(self, node: str) -> None:
        """Put something on ``node``: robots stop in front of it and report it."""
        self.obstacles.add(node)

    def clear_obstacle(self, node: str) -> None:
        self.obstacles.discard(node)

    def robot(self, serial: str) -> SimRobot:
        return self._robots[serial]

    @property
    def robots(self) -> list[SimRobot]:
        return [self._robots[serial] for serial in sorted(self._robots)]

    def deliver(self, messages: Iterable[Outbound], now_s: float) -> int:
        """Hand messages to their robots. Messages for unknown serials are counted and dropped."""
        delivered = 0
        for message in messages:
            robot = self._robots.get(message.serial)
            if robot is None:
                self.dropped += 1
                continue
            robot.receive(message.topic, message.payload, now_s)
            delivered += 1
        return delivered

    def step(self, now_s: float) -> list[Uplink]:
        """Step every robot once and return everything they publish."""
        uplinks: list[Uplink] = []
        for robot in self.robots:
            uplinks.extend(robot.step(now_s))
        return uplinks
