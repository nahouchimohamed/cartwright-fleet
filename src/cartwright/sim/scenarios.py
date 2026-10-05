"""Run a whole workload through the manager and simulated robots and measure how it went."""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import asdict, dataclass

from cartwright.config import Settings
from cartwright.events import (
    DeadlockDetected,
    DeadlockResolved,
    EventBus,
    TaskStateChanged,
)
from cartwright.fleet import FleetManager
from cartwright.map import Warehouse
from cartwright.sim.demand import Demand
from cartwright.sim.faults import FaultPlan
from cartwright.sim.fleet import SimFleet
from cartwright.sim.hub import InProcessHub
from cartwright.sim.picker import SimPicker
from cartwright.tasks import TaskState

STATION_ORDER = ("standby", "charger", "dock", "pick_bay")


@dataclass(frozen=True, slots=True)
class Scenario:
    """A workload and the fleet that has to clear it. The seed fixes the work completely."""

    robots: int = 6
    tasks: int = 60
    seed: int = 1
    strategy: str = "hungarian"
    max_ticks: int = 20_000
    """The run stops here even if work is left, so a stuck fleet ends the run."""
    picker_ticks: tuple[int, int] = (2, 5)
    """A simulated picker confirms a pick after this many ticks, drawn from the range."""


@dataclass(frozen=True, slots=True)
class RunResult:
    map: str
    robots: int
    tasks: int
    seed: int
    strategy: str
    ticks: int
    completed: int
    failed: int
    mean_wait_ticks: float
    """From submission until a robot is assigned."""
    p95_task_ticks: float
    """From submission until the task is done, the 95th percentile of the finished tasks."""
    deadlocks_detected: int
    """Cycles of robots waiting on each other that traffic control saw."""
    deadlocks_resolved: int
    """Side-steps made to break such a cycle."""
    deadlocks_unresolved: int
    """Cycles still standing when the run ended. A cycle that cleared later does not count."""
    robot_utilization: float
    """The share of robot-ticks spent on a task: driving, waiting for a pick or unloading."""

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def start_nodes(wh: Warehouse, count: int) -> list[str]:
    """Where ``count`` robots begin: standby cells, then chargers and docks, then free aisle."""
    nodes: list[str] = []
    for kind in STATION_ORDER:
        nodes.extend(s.node for s in sorted(wh.stations_of(kind), key=lambda s: s.name))
    taken = set(nodes)
    rest = sorted(
        (n for n in wh.nodes if n not in taken), key=lambda n: (-wh.coords(n)[1], wh.coords(n)[0])
    )
    nodes.extend(rest)
    if count > len(nodes):
        raise ValueError(f"map {wh.name} has room for {len(nodes)} robots, not {count}")
    return nodes[:count]


def percentile(values: Sequence[float], q: float) -> float:
    """Nearest-rank percentile; 0 for an empty list."""
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(math.ceil(q / 100 * len(ordered)), 1)
    return float(ordered[rank - 1])


class ScenarioRun:
    """A scenario that is being played: the manager, the robots and what has been counted."""

    def __init__(
        self,
        wh: Warehouse,
        scenario: Scenario,
        settings: Settings | None = None,
        *,
        hub: InProcessHub | None = None,
        faults: FaultPlan | None = None,
    ) -> None:
        base = (settings or Settings()).model_dump()
        config = Settings.model_validate(
            {**base, "fleet": {**base["fleet"], "strategy": scenario.strategy}}
        )
        self.wh = wh
        self.scenario = scenario
        self.counts = {"detected": 0, "resolved": 0}
        self._assigned: dict[str, float] = {}
        self._finished: dict[str, float] = {}
        self._busy = 0
        bus = EventBus()
        bus.subscribe(DeadlockDetected, lambda e: self._count("detected"))
        bus.subscribe(DeadlockResolved, lambda e: self._count("resolved"))
        bus.subscribe(TaskStateChanged, self._on_change)
        self.manager = FleetManager(wh, config, bus=bus)
        self.fleet = SimFleet(self.manager, hub, faults=faults)
        for number, node in enumerate(start_nodes(wh, scenario.robots), start=1):
            self.fleet.add_robot(f"amr-{number:02d}", node)
        tick_s = self.fleet.tick_s
        low, high = scenario.picker_ticks
        self.picker = SimPicker(self.manager, scenario.seed + 1, (low * tick_s, high * tick_s))
        demand = Demand(wh, scenario.seed)
        work = [self.manager.submit(demand.next(), 0.0) for _ in range(scenario.tasks)]
        self.ids = {task.id for task in work}
        self._serials = [robot.serial for robot in self.fleet.hub.robots]

    def _count(self, name: str) -> None:
        self.counts[name] += 1

    def _on_change(self, event: TaskStateChanged) -> None:
        if event.new == TaskState.ASSIGNED.value:
            self._assigned.setdefault(event.task_id, event.at_s)
        elif event.new == TaskState.DONE.value:
            self._finished[event.task_id] = event.at_s

    @property
    def done(self) -> bool:
        """Every task is finished, or the time is up."""
        if self.fleet.ticks >= self.scenario.max_ticks:
            return True
        return all(self.manager.task(task_id).is_terminal for task_id in self.ids)

    def step(self) -> None:
        self.fleet.step()
        self.picker.step(self.fleet.now_s)
        manager = self.manager
        # A robot whose first messages were lost is not known to the manager yet.
        self._busy += sum(
            manager.robot_status(serial) == "working"
            for serial in self._serials
            if serial in manager.registry
        )

    def result(self) -> RunResult:
        tick_s = self.fleet.tick_s
        manager = self.manager
        waits = [
            (self._assigned[i] - manager.task(i).created_at_s) / tick_s
            for i in self.ids
            if i in self._assigned
        ]
        latencies = [
            (self._finished[i] - manager.task(i).created_at_s) / tick_s
            for i in self.ids
            if i in self._finished
        ]
        robot_ticks = max(self.fleet.ticks, 1) * len(self._serials)
        return RunResult(
            map=self.wh.name,
            robots=self.scenario.robots,
            tasks=self.scenario.tasks,
            seed=self.scenario.seed,
            strategy=self.scenario.strategy,
            ticks=self.fleet.ticks,
            completed=len(latencies),
            failed=sum(manager.task(i).state is TaskState.FAILED for i in self.ids),
            mean_wait_ticks=round(sum(waits) / len(waits), 2) if waits else 0.0,
            p95_task_ticks=percentile(latencies, 95),
            deadlocks_detected=self.counts["detected"],
            deadlocks_resolved=self.counts["resolved"],
            deadlocks_unresolved=len(manager.traffic.deadlocks()),
            robot_utilization=round(self._busy / robot_ticks, 3),
        )


def run_scenario(
    wh: Warehouse,
    scenario: Scenario,
    settings: Settings | None = None,
    *,
    hub: InProcessHub | None = None,
    faults: FaultPlan | None = None,
) -> RunResult:
    """Release every task at once and step the fleet until all are finished or time runs out.

    A ``hub`` with a bad network and a plan of ``faults`` make the run harder; without them the
    transport is perfect and no robot fails.
    """
    run = ScenarioRun(wh, scenario, settings, hub=hub, faults=faults)
    while not run.done:
        run.step()
    return run.result()
