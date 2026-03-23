import pytest

from cartwright.events import TaskStateChanged
from cartwright.fleet import UnknownRobot
from cartwright.tasks import Task, TaskKind, TaskState
from fleet_helpers import OrderAudit, events_of, make_fleet, run_audited, settings

NO_PARKING = settings(fleet={"park_idle": False})


def haul(**fields):
    return Task.transport("x2y0", "x6y0", **fields)


def one_robot(wh, **kwargs):
    return make_fleet(wh, {"amr-1": "x0y0"}, config=NO_PARKING, **kwargs)


def advance(fleet, audit, ticks):
    target = fleet.ticks + ticks
    run_audited(fleet, audit, until=lambda: fleet.ticks >= target, max_ticks=ticks)


def test_a_paused_robot_stands_still_until_resumed(corridor_wh):
    fleet, _ = one_robot(corridor_wh)
    audit = OrderAudit()
    task = fleet.manager.submit(haul())
    run_audited(fleet, audit, until=lambda: task.state is TaskState.IN_PROGRESS, max_ticks=40)
    fleet.manager.pause("amr-1")
    advance(fleet, audit, 3)
    robot = fleet.hub.robot("amr-1")
    where = robot.node
    advance(fleet, audit, 10)
    assert robot.node == where and task.state is TaskState.IN_PROGRESS
    fleet.manager.resume("amr-1")
    run_audited(fleet, audit, until=lambda: task.state is TaskState.DONE, max_ticks=100)
    assert audit.instants["amr-1"] == ["startPause", "stopPause"]


def test_unknown_robots_cannot_be_controlled(corridor_wh):
    fleet, _ = one_robot(corridor_wh)
    for call in (fleet.manager.pause, fleet.manager.resume, fleet.manager.cancel_order):
        with pytest.raises(UnknownRobot):
            call("amr-9")


def test_cancelling_an_order_puts_the_task_back_in_the_queue(corridor_wh):
    fleet, _ = one_robot(corridor_wh)
    audit = OrderAudit()
    task = fleet.manager.submit(haul())
    run_audited(fleet, audit, until=lambda: task.state is TaskState.IN_PROGRESS, max_ticks=40)
    first_order = audit.sent["amr-1"][0].order_id
    assert fleet.manager.cancel_order("amr-1") is task
    assert task.state is TaskState.QUEUED and task.robot is None
    assert fleet.manager.task_of("amr-1") is None
    run_audited(fleet, audit, until=lambda: task.state is TaskState.DONE, max_ticks=200)
    assert audit.problems == []
    assert audit.sent["amr-1"][-1].order_id != first_order
    assert "cancelOrder" in audit.instants["amr-1"]


def test_the_cancelled_task_is_finished_by_whoever_is_free(demo_wh):
    fleet, events = make_fleet(demo_wh, {"amr-1": "x10y13", "amr-2": "x12y13"})
    task = fleet.manager.submit(Task.transport("x8y4", "dock-1"))
    fleet.run_until(lambda: task.state is TaskState.IN_PROGRESS, max_ticks=40)
    fleet.manager.cancel_order(task.robot)
    fleet.run_until(lambda: task.state is TaskState.DONE, max_ticks=300)
    path = [(e.old, e.new) for e in events_of(events, TaskStateChanged) if e.task_id == task.id]
    assert ("IN_PROGRESS", "QUEUED") in path and path[-1] == ("IN_PROGRESS", "DONE")


def test_automatic_trips_are_cancelled_not_queued(corridor_wh):
    fleet, _ = make_fleet(corridor_wh, {"amr-1": "x3y0"})
    fleet.run_until(lambda: fleet.manager.task_of("amr-1") is not None, max_ticks=10)
    trip = fleet.manager.task_of("amr-1")
    assert trip.kind is TaskKind.PARK and trip.auto
    assert fleet.manager.cancel_order("amr-1") is trip
    assert trip.state is TaskState.CANCELLED


def test_an_idle_robot_has_nothing_to_cancel(corridor_wh):
    fleet, _ = one_robot(corridor_wh)
    audit = OrderAudit()
    advance(fleet, audit, 3)
    assert fleet.manager.cancel_order("amr-1") is None
    advance(fleet, audit, 3)
    assert audit.instants["amr-1"] == []
