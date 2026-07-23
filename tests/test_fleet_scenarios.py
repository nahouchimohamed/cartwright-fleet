"""Whole-system runs on the demo map: simulated robots, real manager, no shortcuts."""

from cartwright.events import DeadlockUnresolved
from cartwright.tasks import Task, TaskState
from fleet_helpers import OrderAudit, events_of, make_fleet, nodes_of, run_audited

PICK_LISTS = [
    ([("x4y2", "SKU-01", 1), ("x8y2", "SKU-02", 2)], "dock-1"),
    ([("x12y6", "SKU-03", 1), ("x16y6", "SKU-04", 1), ("x20y6", "SKU-05", 3)], "dock-2"),
    ([("x0y10", "SKU-06", 2)], "dock-1"),
    ([("x8y10", "SKU-07", 1), ("x4y10", "SKU-08", 1)], "dock-2"),
    ([("x20y2", "SKU-09", 4), ("x16y2", "SKU-10", 1)], "dock-1"),
    ([("x24y6", "SKU-11", 1), ("x12y10", "SKU-12", 1)], "dock-2"),
]
STANDBY = {"amr-1": "x10y14", "amr-2": "x12y14", "amr-3": "x14y14"}


class Watch:
    """Records where every robot is after every tick and confirms picks like a quick picker."""

    def __init__(self, fleet):
        self.fleet = fleet
        self.frames: list[dict[str, str]] = []

    def __call__(self, fleet):
        self.frames.append(nodes_of(fleet))
        for task in fleet.manager.tasks(TaskState.IN_PROGRESS):
            if fleet.manager.awaiting_confirmation(task.id) is not None:
                fleet.manager.confirm(task.id)

    def collisions(self) -> list[str]:
        found = []
        for tick, frame in enumerate(self.frames, 1):
            if len(set(frame.values())) != len(frame):
                found.append(f"tick {tick}: two robots on one node {frame}")
        for tick, (before, after) in enumerate(zip(self.frames, self.frames[1:], strict=False), 2):
            for a in before:
                for b in before:
                    swapped = before[a] == after[b] and before[b] == after[a]
                    if a < b and swapped and before[a] != before[b]:
                        found.append(f"tick {tick}: {a} and {b} swapped places")
        return found


def test_three_robots_work_through_six_pick_lists_without_sharing_a_node(demo_wh):
    fleet, events = make_fleet(demo_wh, STANDBY)
    tasks = [
        fleet.manager.submit(Task.pick_assist(picks, dropoff)) for picks, dropoff in PICK_LISTS
    ]
    audit, watch = OrderAudit(), Watch(fleet)
    ticks = run_audited(
        fleet,
        audit,
        until=lambda: all(t.state is TaskState.DONE for t in tasks),
        max_ticks=400,
        observe=watch,
    )
    assert audit.problems == []
    assert watch.collisions() == []
    assert events_of(events, DeadlockUnresolved) == []
    assert {t.robot for t in tasks} <= set(STANDBY)
    assert ticks < 300
