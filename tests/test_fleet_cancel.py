import pytest

from cartwright.events import TaskPriorityChanged, TaskStateChanged
from cartwright.fleet import TaskFinished, TaskRejected, UnknownTask
from cartwright.store import SqliteStore
from cartwright.tasks import Task, TaskState
from fleet_helpers import OrderAudit, events_of, make_fleet, run_audited, settings

NO_PARKING = settings(fleet={"park_idle": False})


def haul(**fields):
    return Task.transport("x2y0", "x4y0", **fields)


def one_robot(wh, **kwargs):
    return make_fleet(wh, {"amr-1": "x0y0"}, config=NO_PARKING, **kwargs)


def test_a_queued_task_can_be_cancelled(corridor_wh):
    fleet, events = make_fleet(corridor_wh, {}, config=NO_PARKING)
    task = fleet.manager.submit(haul())
    assert fleet.manager.cancel(task.id) is task
    assert task.state is TaskState.CANCELLED and task.finished_at_s is not None
    assert [(e.old, e.new) for e in events_of(events, TaskStateChanged)] == [
        ("NEW", "QUEUED"),
        ("QUEUED", "CANCELLED"),
    ]


def test_a_cancelled_task_is_never_assigned(corridor_wh):
    fleet, _ = one_robot(corridor_wh)
    task = fleet.manager.submit(haul())
    fleet.manager.cancel(task.id)
    fleet.run(10)
    assert task.state is TaskState.CANCELLED and fleet.manager.task_of("amr-1") is None


def test_a_task_under_way_is_cancelled_and_the_robot_stops(corridor_wh):
    fleet, _ = one_robot(corridor_wh)
    audit = OrderAudit()
    task = fleet.manager.submit(haul())
    run_audited(fleet, audit, until=lambda: task.state is TaskState.IN_PROGRESS, max_ticks=40)
    fleet.manager.cancel(task.id)
    run_audited(fleet, audit, until=lambda: not fleet.hub.robot("amr-1").is_busy, max_ticks=20)
    assert task.state is TaskState.CANCELLED and fleet.manager.task_of("amr-1") is None
    assert audit.instants["amr-1"] == ["cancelOrder"]


def test_cancelling_a_task_that_was_only_assigned(corridor_wh):
    fleet, _ = one_robot(corridor_wh)
    audit = OrderAudit()
    task = fleet.manager.submit(haul())
    run_audited(fleet, audit, until=lambda: task.state is TaskState.ASSIGNED, max_ticks=5)
    fleet.manager.cancel(task.id)
    fleet.run(10)
    assert not fleet.hub.robot("amr-1").is_busy
    assert fleet.manager.task_of("amr-1") is None


def test_the_robot_takes_new_work_after_a_cancel(corridor_wh):
    fleet, _ = one_robot(corridor_wh)
    audit = OrderAudit()
    first = fleet.manager.submit(haul())
    run_audited(fleet, audit, until=lambda: first.state is TaskState.IN_PROGRESS, max_ticks=40)
    fleet.manager.cancel(first.id)
    second = fleet.manager.submit(haul())
    run_audited(fleet, audit, until=lambda: second.state is TaskState.DONE, max_ticks=100)
    assert audit.problems == [] and first.state is TaskState.CANCELLED


def test_a_pick_that_waits_for_the_picker_can_be_cancelled(corridor_wh):
    fleet, _ = one_robot(corridor_wh)
    pick = fleet.manager.submit(Task.pick_assist([("x2y0", "SKU-1", 1)], "x4y0"))
    fleet.run_until(lambda: fleet.manager.awaiting_confirmation(pick.id) is not None, max_ticks=40)
    fleet.manager.cancel(pick.id)
    assert fleet.manager.awaiting_confirmation(pick.id) is None
    fleet.run_until(lambda: not fleet.hub.robot("amr-1").is_busy, max_ticks=20)


def test_cancelling_releases_the_locks_ahead_of_the_robot(corridor_wh):
    fleet, _ = one_robot(corridor_wh)
    task = fleet.manager.submit(haul())
    fleet.run_until(lambda: task.state is TaskState.IN_PROGRESS, max_ticks=40)
    fleet.manager.cancel(task.id)
    assert set(fleet.manager.traffic.locks.snapshot()) == {fleet.manager.traffic.position("amr-1")}


def test_finished_and_unknown_tasks_cannot_be_cancelled(corridor_wh):
    fleet, _ = one_robot(corridor_wh)
    task = fleet.manager.submit(haul())
    fleet.run_until(lambda: task.state is TaskState.DONE, max_ticks=80)
    with pytest.raises(TaskFinished, match="already DONE"):
        fleet.manager.cancel(task.id)
    with pytest.raises(UnknownTask):
        fleet.manager.cancel("t-99999")


def test_a_lost_cancel_is_repeated_until_the_robot_stops(corridor_wh):
    fleet, _ = one_robot(corridor_wh)
    pick = fleet.manager.submit(Task.pick_assist([("x2y0", "SKU-1", 1)], "x4y0"))
    fleet.run_until(lambda: fleet.manager.awaiting_confirmation(pick.id) is not None, max_ticks=40)
    robot = fleet.hub.robot("amr-1")
    receive = robot.receive
    fleet.manager.cancel(pick.id)

    def deaf_for_a_while(topic, payload, now_s):
        if fleet.ticks >= 30 or topic != "instantActions":
            receive(topic, payload, now_s)

    robot.receive = deaf_for_a_while
    audit = OrderAudit()
    run_audited(fleet, audit, until=lambda: not robot.is_busy, max_ticks=100)
    assert len(audit.instants["amr-1"]) >= 2


def test_priority_decides_which_queued_task_goes_first(corridor_wh):
    fleet, _ = one_robot(corridor_wh)
    low = fleet.manager.submit(haul(priority=2))
    high = fleet.manager.submit(haul(priority=5))
    fleet.manager.set_priority(low.id, 9)
    fleet.run(2)
    assert low.state is TaskState.ASSIGNED and high.state is TaskState.QUEUED


def test_priority_of_a_task_under_way_reaches_traffic_control(corridor_wh):
    fleet, events = one_robot(corridor_wh)
    task = fleet.manager.submit(haul(priority=3))
    fleet.run_until(lambda: task.state is TaskState.IN_PROGRESS, max_ticks=40)
    fleet.manager.set_priority(task.id, 8)
    assert fleet.manager.traffic.priority("amr-1") == 8
    (changed,) = events_of(events, TaskPriorityChanged)
    assert (changed.task_id, changed.old, changed.new) == (task.id, 3, 8)


def test_setting_the_same_priority_changes_nothing(corridor_wh):
    fleet, events = one_robot(corridor_wh)
    task = fleet.manager.submit(haul(priority=4))
    fleet.manager.set_priority(task.id, 4)
    assert events_of(events, TaskPriorityChanged) == []


def test_priority_must_be_in_range_and_the_task_open(corridor_wh):
    fleet, _ = one_robot(corridor_wh)
    task = fleet.manager.submit(haul())
    with pytest.raises(TaskRejected, match="between 0 and 9"):
        fleet.manager.set_priority(task.id, 10)
    fleet.manager.cancel(task.id)
    with pytest.raises(TaskFinished):
        fleet.manager.set_priority(task.id, 1)
    with pytest.raises(UnknownTask):
        fleet.manager.set_priority("t-99999", 1)


def test_the_store_keeps_cancellations_and_priorities(corridor_wh):
    fleet, _ = one_robot(corridor_wh)
    store = SqliteStore()
    store.attach(fleet.manager)
    kept = fleet.manager.submit(haul())
    dropped = fleet.manager.submit(haul())
    fleet.manager.set_priority(kept.id, 7)
    fleet.manager.cancel(dropped.id)
    assert store.get_task(kept.id).priority == 7
    assert store.get_task(dropped.id).state is TaskState.CANCELLED
