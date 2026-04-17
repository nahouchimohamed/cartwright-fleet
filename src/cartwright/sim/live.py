"""A simulated fleet attached to a running service, for demos and local development."""

from __future__ import annotations

from dataclasses import dataclass

from cartwright.fleet import FleetManager, Outbound
from cartwright.sim.demand import Demand
from cartwright.sim.hub import InProcessHub
from cartwright.sim.picker import SimPicker
from cartwright.sim.robot import SimRobot
from cartwright.tasks import TaskState

OPEN_STATES = (TaskState.QUEUED, TaskState.ASSIGNED, TaskState.IN_PROGRESS)


@dataclass(frozen=True, slots=True)
class SimOptions:
    robots: int = 6
    backlog: int = 12
    """Tasks are drawn whenever fewer than this many are open. Zero leaves the work to the API."""
    seed: int = 1
    picker: bool = True
    """A simulated picker confirms picks. Turn it off to confirm them by hand."""
    picker_delay_s: tuple[float, float] = (2.0, 5.0)


class LiveSimulation:
    """Robots on an in-process hub that follow the service's tick, plus a steady supply of work.

    Register :meth:`after_step` with :attr:`Service.step_hooks <cartwright.api.Service>`: after
    every manager tick it delivers what the manager sent, steps the robots, hands their messages
    back and tops up the backlog.
    """

    def __init__(self, manager: FleetManager, options: SimOptions | None = None) -> None:
        self.manager = manager
        self.options = options or SimOptions()
        wh = manager.wh
        starts = [s.node for s in sorted(wh.stations_of("standby"), key=lambda s: s.name)]
        if len(starts) < self.options.robots:
            raise ValueError(
                f"map {wh.name} has {len(starts)} standby stations for {self.options.robots} robots"
            )
        self.hub = InProcessHub()
        for number, node in enumerate(starts[: self.options.robots], start=1):
            self.hub.add(SimRobot(f"amr-{number:02d}", wh, node))
        self.demand = Demand(wh, self.options.seed)
        self.picker = (
            SimPicker(manager, self.options.seed + 1, self.options.picker_delay_s)
            if self.options.picker
            else None
        )

    def after_step(self, out: list[Outbound], now_s: float) -> None:
        self.hub.deliver(out, now_s)
        for uplink in self.hub.step(now_s):
            self.manager.on_message(uplink.serial, uplink.topic, uplink.payload, now_s)
        if self.picker is not None:
            self.picker.step(now_s)
        self.top_up(now_s)

    def open_tasks(self) -> int:
        return sum(len(self.manager.tasks(state)) for state in OPEN_STATES)

    def top_up(self, now_s: float) -> None:
        """Submit one task per tick while the backlog is short, so the load builds up smoothly."""
        if self.open_tasks() < self.options.backlog:
            self.manager.submit(self.demand.next(), now_s)
