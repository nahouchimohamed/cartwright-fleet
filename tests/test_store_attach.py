from cartwright.store import SqliteStore
from cartwright.tasks import Task, TaskKind, TaskState
from fleet_helpers import make_fleet


def haul(**fields):
    return Task.transport("x2y0", "x4y0", **fields)


def test_a_submitted_task_is_saved_at_once(corridor_wh):
    fleet, _ = make_fleet(corridor_wh, {})
    store = SqliteStore()
    store.attach(fleet.manager)
    task = fleet.manager.submit(haul(external_ref="WMS-1"), now_s=7.0)
    stored = store.get_task(task.id)
    assert stored == task and stored.state is TaskState.QUEUED
    assert store.find_task_by_ref("WMS-1").id == task.id


def test_every_state_change_is_saved_and_logged(corridor_wh):
    fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"})
    store = SqliteStore()
    store.attach(fleet.manager)
    task = fleet.manager.submit(haul())
    fleet.run_until(lambda: task.state is TaskState.DONE, max_ticks=60)
    assert store.get_task(task.id) == task
    changes = [
        (e.payload["old"], e.payload["new"])
        for e in store.events(kind="task_state_changed")
        if e.payload["task_id"] == task.id
    ]
    assert changes == [
        ("NEW", "QUEUED"),
        ("QUEUED", "ASSIGNED"),
        ("ASSIGNED", "IN_PROGRESS"),
        ("IN_PROGRESS", "DONE"),
    ]


def test_all_kinds_of_events_reach_the_log(corridor_wh):
    fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"})
    store = SqliteStore()
    store.attach(fleet.manager)
    fleet.manager.submit(Task.pick_assist([("x2y0", "SKU-1", 1)], "x4y0"))
    fleet.run_until(
        lambda: fleet.manager.awaiting_confirmation("t-00001") is not None, max_ticks=40
    )
    fleet.run(1)
    kinds = {e.kind for e in store.events(limit=1000)}
    assert {"task_state_changed", "robot_state_changed", "pick_requested"} <= kinds


def test_events_keep_the_manager_clock(corridor_wh):
    fleet, _ = make_fleet(corridor_wh, {})
    store = SqliteStore()
    store.attach(fleet.manager)
    fleet.manager.submit(haul(), now_s=12.5)
    (event,) = store.events()
    assert event.at_s == 12.5 and event.payload["kind"] == "task_state_changed"


def test_automatic_trips_are_stored_with_the_others(corridor_wh):
    fleet, _ = make_fleet(corridor_wh, {"amr-1": "x3y0"})
    store = SqliteStore()
    store.attach(fleet.manager)
    fleet.run(4)
    (trip,) = store.list_tasks()
    assert trip.kind is TaskKind.PARK and trip.auto


def test_a_broken_store_never_stops_the_manager(corridor_wh):
    fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"})
    store = SqliteStore()
    store.attach(fleet.manager)
    store.close()
    task = fleet.manager.submit(haul())
    fleet.run_until(lambda: task.state is TaskState.DONE, max_ticks=60)
    assert fleet.manager.bus.handler_errors >= 4
