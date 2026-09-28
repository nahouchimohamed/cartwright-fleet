import pytest

from cartwright.events import TaskStateChanged
from cartwright.fleet import DuplicateTask, FleetManager
from cartwright.store import SqliteStore
from cartwright.tasks import Task, TaskKind, TaskState
from cartwright.traffic import Blockage
from fleet_helpers import OrderAudit, events_of, make_fleet, restart, run_audited, settings

NO_PARKING = settings(fleet={"park_idle": False})


def haul(task_id="", state=TaskState.QUEUED, **fields):
    robot = "amr-1" if state in (TaskState.ASSIGNED, TaskState.IN_PROGRESS) else None
    return Task.transport("x2y0", "x4y0", id=task_id, state=state, robot=robot, **fields)


@pytest.fixture
def manager(corridor_wh):
    return FleetManager(corridor_wh, NO_PARKING)


def test_finished_tasks_come_back_as_history(manager):
    done = haul("t-00001", TaskState.DONE, external_ref="WMS-1")
    cancelled = haul("t-00002", TaskState.CANCELLED)
    summary = manager.restore([done, cancelled])
    assert (summary.loaded, summary.requeued, summary.dropped) == (2, (), ())
    assert manager.task("t-00001") is done and manager.task("t-00002") is cancelled
    assert [t.id for t in manager.tasks(TaskState.DONE)] == ["t-00001"]
    with pytest.raises(DuplicateTask):
        manager.submit(haul(external_ref="WMS-1"))


def test_tasks_that_were_under_way_are_queued_again(manager):
    events = []
    manager.bus.subscribe(TaskStateChanged, events.append)
    assigned = haul("t-00001", TaskState.ASSIGNED)
    moving = haul("t-00002", TaskState.IN_PROGRESS, stop_index=1)
    waiting = haul("t-00003")
    summary = manager.restore([assigned, moving, waiting])
    assert summary.requeued == ("t-00001", "t-00002")
    for task in (assigned, moving, waiting):
        assert task.state is TaskState.QUEUED and task.robot is None and task.stop_index == 0
    assert [(e.task_id, e.old, e.new) for e in events] == [
        ("t-00001", "ASSIGNED", "QUEUED"),
        ("t-00002", "IN_PROGRESS", "QUEUED"),
    ]


def test_automatic_trips_are_cancelled_not_resumed(manager):
    park = Task.park("x0y0", id="t-00001", auto=True, state=TaskState.IN_PROGRESS, robot="amr-1")
    charge = Task.charge("x0y1", id="t-00002", auto=True, state=TaskState.ASSIGNED, robot="amr-1")
    summary = manager.restore([park, charge])
    assert summary.dropped == ("t-00001", "t-00002") and summary.requeued == ()
    assert park.state is charge.state is TaskState.CANCELLED
    assert park.kind is TaskKind.PARK


def test_new_ids_continue_after_the_stored_ones(manager):
    manager.restore([haul("t-00007", TaskState.DONE)])
    assert manager.submit(haul()).id == "t-00008"


def test_restore_only_works_on_a_fresh_manager(manager):
    manager.submit(haul())
    with pytest.raises(RuntimeError, match="no tasks"):
        manager.restore([])


def test_order_numbers_continue_where_the_old_manager_stopped(corridor_wh):
    fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"}, config=NO_PARKING)
    fleet.manager.restore([], order_seq=41)
    audit = OrderAudit()
    task = fleet.manager.submit(haul())
    run_audited(fleet, audit, until=lambda: task.state is TaskState.DONE, max_ticks=80)
    assert [o.order_id for o in audit.sent["amr-1"]] == ["ord-000042"]


def test_the_order_counter_is_saved_with_the_tasks(corridor_wh):
    fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"}, config=NO_PARKING)
    store = SqliteStore()
    store.attach(fleet.manager)
    task = fleet.manager.submit(haul())
    fleet.run_until(lambda: task.state is TaskState.DONE, max_ticks=80)
    assert store.get_meta("order_seq") == "1"


def test_work_resumes_after_a_restart(corridor_wh, tmp_path):
    path = tmp_path / "fleet.db"
    fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"}, config=NO_PARKING)
    store = SqliteStore(path)
    store.attach(fleet.manager)
    first = fleet.manager.submit(haul(external_ref="WMS-1"))
    second = fleet.manager.submit(haul(external_ref="WMS-2"))
    before = OrderAudit()
    run_audited(fleet, before, until=lambda: first.state is TaskState.IN_PROGRESS, max_ticks=40)
    store.close()  # the process dies while the robot is driving

    reopened = SqliteStore(path)
    again, events = restart(fleet)
    reopened.attach(again.manager)
    summary = reopened.recover(again.manager)
    assert summary.loaded == 2 and summary.requeued == (first.id,)

    after = OrderAudit()
    run_audited(
        again,
        after,
        until=lambda: all(t.state is TaskState.DONE for t in again.manager.tasks()),
        max_ticks=400,
    )
    assert after.problems == []
    assert not {o.order_id for o in before.sent["amr-1"]} & {
        o.order_id for o in after.sent["amr-1"]
    }
    assert after.instants["amr-1"] == ["cancelOrder"]
    assert {t.id: t.state for t in reopened.list_tasks()} == {
        first.id: TaskState.DONE,
        second.id: TaskState.DONE,
    }
    path_of_first = [
        (e.old, e.new) for e in events_of(events, TaskStateChanged) if e.task_id == first.id
    ]
    assert path_of_first == [
        ("IN_PROGRESS", "QUEUED"),
        ("QUEUED", "ASSIGNED"),
        ("ASSIGNED", "IN_PROGRESS"),
        ("IN_PROGRESS", "DONE"),
    ]


def test_an_order_nobody_knows_is_cancelled_once(corridor_wh):
    fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"}, config=NO_PARKING)
    task = fleet.manager.submit(haul())
    fleet.run_until(lambda: task.state is TaskState.IN_PROGRESS, max_ticks=40)
    again, _ = restart(fleet)
    audit = OrderAudit()
    new = again.manager.submit(haul(external_ref="WMS-9"))
    run_audited(again, audit, until=lambda: new.state is TaskState.DONE, max_ticks=400)
    assert audit.instants["amr-1"] == ["cancelOrder"]
    assert audit.problems == []


def test_a_lost_cancel_is_sent_again(corridor_wh):
    fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"}, config=NO_PARKING)
    pick = fleet.manager.submit(Task.pick_assist([("x2y0", "SKU-1", 1)], "x4y0"))
    fleet.run_until(lambda: fleet.manager.awaiting_confirmation(pick.id) is not None, max_ticks=40)
    again, _ = restart(fleet)
    robot = again.hub.robot("amr-1")
    receive = robot.receive

    def deaf_to_instant_actions_at_first(topic, payload, now_s):
        if again.ticks >= 25 or topic != "instantActions":
            receive(topic, payload, now_s)

    robot.receive = deaf_to_instant_actions_at_first
    assert robot.is_busy
    audit = OrderAudit()
    run_audited(again, audit, until=lambda: not robot.is_busy, max_ticks=100)
    sent = audit.instants["amr-1"]
    assert len(sent) >= 2 and set(sent) == {"cancelOrder"}


def test_closed_nodes_come_back_after_a_restart(corridor_wh, tmp_path):
    path = tmp_path / "fleet.db"
    fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"}, config=NO_PARKING)
    fleet.manager.block("x4y0")
    fleet.manager.block("x2y0", ttl_s=600.0)
    store = SqliteStore(path)
    store.save_blockages(fleet.manager.blockages.active())
    store.close()

    reopened = SqliteStore(path)
    again, _ = restart(fleet)
    reopened.attach(again.manager)
    summary = reopened.recover(again.manager)
    assert summary.blockages == 2
    assert again.manager.blockages.active() == fleet.manager.blockages.active()
    assert again.manager.traffic.closed == frozenset({"x2y0", "x4y0"})


def test_a_restored_closure_still_holds_tasks_back(corridor_wh):
    fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"}, config=NO_PARKING)
    store = SqliteStore()
    store.save_blockages([Blockage("x4y0", "api", 0.0)])
    again, _ = restart(fleet)
    store.recover(again.manager)
    task = again.manager.submit(Task.transport("x2y0", "x6y0"))
    again.run(20)
    waiting = task.state
    again.manager.unblock("x4y0")
    again.run_until(lambda: task.state is TaskState.DONE, max_ticks=80)
    assert waiting is TaskState.QUEUED
