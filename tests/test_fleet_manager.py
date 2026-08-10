import pytest

from cartwright.allocation import Capabilities
from cartwright.events import (
    DeadlockDetected,
    DeadlockResolved,
    RobotStateChanged,
    TaskStateChanged,
)
from cartwright.fleet import DuplicateTask, FleetManager, TaskRejected
from cartwright.map import Warehouse
from cartwright.protocol.enums import Topic
from cartwright.sim import Fault, FaultKind, FaultPlan
from cartwright.tasks import Requirements, Task, TaskState
from fleet_helpers import (
    OrderAudit,
    events_of,
    make_fleet,
    nodes_of,
    run_audited,
    settings,
)


def haul(pickup="x3y0", dropoff="x6y0", **fields):
    return Task.transport(pickup, dropoff, **fields)


def done(fleet, *tasks):
    return lambda: all(t.state is TaskState.DONE for t in tasks)


class TestSubmit:
    def test_ids_are_assigned_in_order(self, corridor_wh):
        manager = FleetManager(corridor_wh)
        first = manager.submit(haul())
        second = manager.submit(haul())
        assert (first.id, second.id) == ("t-00001", "t-00002")
        assert manager.tasks() == [first, second]

    def test_a_given_id_is_kept_and_cannot_be_reused(self, corridor_wh):
        manager = FleetManager(corridor_wh)
        manager.submit(haul(id="custom"))
        assert manager.task("custom") is not None
        with pytest.raises(TaskRejected, match="already exists"):
            manager.submit(haul(id="custom"))

    def test_generated_ids_skip_ids_taken_by_callers(self, corridor_wh):
        manager = FleetManager(corridor_wh)
        manager.submit(haul(id="t-00001"))
        assert manager.submit(haul()).id == "t-00002"

    def test_timestamps_follow_the_manager_clock(self, corridor_wh):
        manager = FleetManager(corridor_wh)
        task = manager.submit(haul(), now_s=42.0)
        assert task.created_at_s == task.updated_at_s == 42.0
        assert task.state is TaskState.QUEUED

    def test_an_event_is_published(self, corridor_wh):
        fleet, events = make_fleet(corridor_wh, {})
        task = fleet.manager.submit(haul())
        (event,) = events_of(events, TaskStateChanged)
        assert (event.task_id, event.old, event.new) == (task.id, "NEW", "QUEUED")

    def test_the_same_external_ref_is_a_duplicate(self, corridor_wh):
        manager = FleetManager(corridor_wh)
        first = manager.submit(haul(external_ref="WMS-1"))
        with pytest.raises(DuplicateTask) as raised:
            manager.submit(haul(external_ref="WMS-1"))
        assert raised.value.existing is first
        assert manager.task_by_ref("WMS-1") is first
        assert manager.task_by_ref("WMS-2") is None

    def test_tasks_that_are_not_queued_are_refused(self, corridor_wh):
        task = haul()
        task.transition(TaskState.CANCELLED, 0.0)
        with pytest.raises(TaskRejected, match="must be QUEUED"):
            FleetManager(corridor_wh).submit(task)

    def test_unknown_locations_are_refused(self, corridor_wh):
        with pytest.raises(TaskRejected, match="unknown location 'nowhere'"):
            FleetManager(corridor_wh).submit(haul("nowhere", "x1y0"))

    def test_stops_that_cannot_be_reached_from_each_other_are_refused(self):
        split = Warehouse("split", [".#."])
        with pytest.raises(TaskRejected, match="cannot be reached"):
            FleetManager(split).submit(haul("x0y0", "x2y0"))

    def test_blocked_stops_are_refused(self):
        wh = Warehouse("blocked", ["..."], blocked=["x1y0"])
        with pytest.raises(TaskRejected, match="x1y0 is blocked"):
            FleetManager(wh).submit(haul("x0y0", "x1y0"))

    def test_filtering_by_state(self, corridor_wh):
        manager = FleetManager(corridor_wh)
        task = manager.submit(haul())
        assert manager.tasks(TaskState.QUEUED) == [task]
        assert manager.tasks(TaskState.DONE) == []


class TestMessages:
    def test_garbage_is_counted_and_dropped(self, corridor_wh):
        manager = FleetManager(corridor_wh)
        manager.on_message("amr-1", "state", {"nonsense": True})
        manager.on_message("amr-1", "no-such-topic", {})
        assert manager.rejected_messages == 2
        assert "amr-1" not in manager.registry

    def test_a_message_for_another_robot_is_refused(self, corridor_wh):
        fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"})
        uplink = next(u for u in fleet.hub.step(1.0) if u.topic is Topic.STATE)
        fleet.manager.on_message("amr-9", uplink.topic, uplink.payload)
        assert fleet.manager.rejected_messages == 1
        assert "amr-9" not in fleet.manager.registry

    def test_robots_are_registered_by_their_first_message(self, corridor_wh):
        fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"})
        assert "amr-1" not in fleet.manager.registry
        fleet.step()
        assert fleet.manager.registry.require("amr-1").online

    def test_declared_capabilities_survive_the_first_message(self, corridor_wh):
        fleet, _ = make_fleet(corridor_wh, {})
        fleet.add_robot("amr-1", "x0y0", capabilities=Capabilities.of(totes=3))
        fleet.step()
        assert fleet.manager.registry.require("amr-1").capabilities.totes == 3


class TestDispatch:
    def test_nothing_happens_without_robots(self, corridor_wh):
        fleet, _ = make_fleet(corridor_wh, {})
        task = fleet.manager.submit(haul())
        fleet.run(5)
        assert task.state is TaskState.QUEUED

    def test_a_task_is_carried_out_by_the_only_robot(self, corridor_wh):
        fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"})
        task = fleet.manager.submit(haul())
        ticks = fleet.run_until(done(fleet, task), max_ticks=40)
        assert ticks <= 12
        assert nodes_of(fleet) == {"amr-1": "x6y0"}
        assert task.robot == "amr-1" and task.stop_index == 2
        assert task.finished_at_s is not None and task.finished_at_s <= fleet.now_s
        assert fleet.manager.task_of("amr-1") is None

    def test_the_task_walks_through_its_states(self, corridor_wh):
        fleet, events = make_fleet(corridor_wh, {"amr-1": "x0y0"})
        task = fleet.manager.submit(haul())
        fleet.run_until(done(fleet, task), max_ticks=40)
        changes = [(e.old, e.new) for e in events_of(events, TaskStateChanged)]
        assert changes == [
            ("NEW", "QUEUED"),
            ("QUEUED", "ASSIGNED"),
            ("ASSIGNED", "IN_PROGRESS"),
            ("IN_PROGRESS", "DONE"),
        ]
        assert {e.robot for e in events_of(events, TaskStateChanged)[1:]} == {"amr-1"}

    def test_robot_status_changes_are_published(self, corridor_wh):
        fleet, events = make_fleet(corridor_wh, {"amr-1": "x0y0"})
        fleet.run(2)
        task = fleet.manager.submit(haul())
        fleet.run_until(done(fleet, task), max_ticks=40)
        fleet.run(2)
        changes = [(e.old, e.new) for e in events_of(events, RobotStateChanged)]
        assert changes == [("unknown", "idle"), ("idle", "working"), ("working", "idle")]

    def test_queued_tasks_wait_for_the_robot_and_run_by_priority(self, corridor_wh):
        fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"})
        low = fleet.manager.submit(haul("x1y0", "x2y0", priority=1))
        high = fleet.manager.submit(haul("x1y0", "x2y0", priority=9))
        fleet.run_until(done(fleet, low, high), max_ticks=80)
        assert high.finished_at_s < low.finished_at_s

    def test_two_robots_take_two_tasks_in_the_same_tick(self, corridor_wh):
        fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0", "amr-2": "x6y0"})
        near_west = fleet.manager.submit(haul("x1y0", "x2y0"))
        near_east = fleet.manager.submit(haul("x5y0", "x4y0"))
        fleet.run_until(lambda: near_west.robot and near_east.robot, max_ticks=10)
        assert (near_west.robot, near_east.robot) == ("amr-1", "amr-2")
        assert near_west.updated_at_s == near_east.updated_at_s

    def test_the_allocator_only_sees_a_window_of_the_queue(self, corridor_wh):
        seen = []

        class Spy:
            name = "spy"

            def assign(self, robots, tasks, ctx):
                seen.append([t.id for t in tasks])
                return {}

        fleet, _ = make_fleet(
            corridor_wh, {"amr-1": "x0y0"}, config=settings(fleet={"allocation_window": 3})
        )
        fleet.manager.strategy = Spy()
        for priority in (1, 7, 3, 9, 7, 2):
            fleet.manager.submit(haul(priority=priority))
        fleet.run(3)
        assert seen[0] == ["t-00004", "t-00002", "t-00005"]

    def test_robots_that_cannot_serve_a_task_leave_it_queued(self, corridor_wh):
        fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"})
        task = fleet.manager.submit(haul(requirements=Requirements(classes=["cold"])))
        fleet.run(6)
        assert task.state is TaskState.QUEUED

    def test_tasks_wait_until_a_capable_robot_connects(self, corridor_wh):
        fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"})
        task = fleet.manager.submit(haul(requirements=Requirements(classes=["cold"])))
        fleet.run(3)
        fleet.add_robot("amr-2", "x1y0", capabilities=Capabilities.of(classes=("amr", "cold")))
        fleet.run_until(done(fleet, task), max_ticks=40)
        assert task.robot == "amr-2"


class TestOrders:
    def test_every_order_and_update_is_valid_and_chained(self, corridor_wh):
        fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"})
        audit = OrderAudit()
        task = fleet.manager.submit(haul())
        run_audited(fleet, audit, until=done(fleet, task), max_ticks=40)
        assert audit.problems == []
        orders = audit.sent["amr-1"]
        assert orders[0].order_update_id == 0 and orders[0].nodes[0].node_id == "x0y0"
        assert [o.order_update_id for o in orders] == list(range(len(orders)))
        assert len({o.order_id for o in orders}) == 1

    def test_the_first_order_releases_only_the_lookahead_window(self, corridor_wh):
        fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"})
        audit = OrderAudit()
        task = fleet.manager.submit(haul())
        run_audited(fleet, audit, until=lambda: bool(audit.sent), max_ticks=10)
        first = audit.sent["amr-1"][0]
        assert [n.released for n in first.nodes] == [True] * 5 + [False] * 2
        assert task.state is TaskState.ASSIGNED

    def test_stop_actions_ride_on_the_nodes_of_their_stops(self, corridor_wh):
        fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"})
        audit = OrderAudit()
        task = fleet.manager.submit(haul())
        run_audited(fleet, audit, until=done(fleet, task), max_ticks=40)
        first = audit.sent["amr-1"][0]
        located = {n.node_id: [a.action_type for a in n.actions] for n in first.nodes if n.actions}
        assert located == {"x3y0": ["load"], "x6y0": ["unload"]}

    def test_a_second_task_gets_a_new_order_id(self, corridor_wh):
        fleet, _ = make_fleet(
            corridor_wh, {"amr-1": "x0y0"}, config=settings(fleet={"park_idle": False})
        )
        audit = OrderAudit()
        first = fleet.manager.submit(haul("x2y0", "x3y0"))
        second = fleet.manager.submit(haul("x3y0", "x1y0"))
        run_audited(fleet, audit, until=done(fleet, first, second), max_ticks=80)
        assert audit.problems == []
        assert len({o.order_id for o in audit.sent["amr-1"]}) == 2

    def test_a_robot_that_does_not_accept_the_order_keeps_the_task_assigned(self, corridor_wh):
        fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"})
        fleet.hub.robot("amr-1").receive = lambda *args, **kwargs: None
        task = fleet.manager.submit(haul())
        fleet.run(8)
        assert task.state is TaskState.ASSIGNED


class TestTraffic:
    def test_two_robots_crossing_in_the_corridor_both_finish(self, corridor_wh):
        cold = Capabilities.of(classes=("amr", "cold"))
        dry = Capabilities.of(classes=("amr", "dry"))
        fleet, events = make_fleet(corridor_wh, {"amr-1": "x0y0", "amr-2": "x6y0"})
        fleet.manager.register_robot("amr-1", cold)
        fleet.manager.register_robot("amr-2", dry)
        east = fleet.manager.submit(
            haul("x6y0", "x5y0", requirements=Requirements(classes=["cold"]))
        )
        west = fleet.manager.submit(
            haul("x0y0", "x1y0", requirements=Requirements(classes=["dry"]))
        )
        audit = OrderAudit()
        seen = []
        run_audited(
            fleet,
            audit,
            until=done(fleet, east, west),
            max_ticks=120,
            observe=lambda f: seen.append(nodes_of(f)),
        )
        assert (east.robot, west.robot) == ("amr-1", "amr-2")
        assert audit.problems == []
        assert all(len(set(frame.values())) == len(frame) for frame in seen)
        assert events_of(events, DeadlockDetected) and events_of(events, DeadlockResolved)

    def test_runs_are_reproducible(self, demo_wh):
        def run_once():
            fleet, _ = make_fleet(demo_wh, {"amr-1": "x0y0", "amr-2": "x4y0", "amr-3": "x8y0"})
            sent = []
            tasks = [
                fleet.manager.submit(haul("x8y4", "x12y4")),
                fleet.manager.submit(haul("x4y8", "x0y8", priority=8)),
                fleet.manager.submit(haul("x16y0", "x12y8")),
                fleet.manager.submit(haul("x0y12", "x20y12")),
            ]
            while not done(fleet, *tasks)():
                sent.extend(m.payload for m in fleet.step())
                assert fleet.ticks < 400
            return sent

        assert run_once() == run_once()


class TestFaults:
    def test_a_silent_robot_is_marked_offline_and_comes_back(self, corridor_wh):
        plan = FaultPlan([Fault(3, "amr-1", FaultKind.OFFLINE, 14)])
        fleet, events = make_fleet(corridor_wh, {"amr-1": "x0y0"}, faults=plan)
        fleet.run(30)
        changes = [(e.old, e.new) for e in events_of(events, RobotStateChanged)]
        assert changes == [("unknown", "idle"), ("idle", "offline"), ("offline", "idle")]
        assert fleet.manager.registry.require("amr-1").online

    def test_a_stalled_robot_still_finishes_its_task(self, corridor_wh):
        plan = FaultPlan([Fault(4, "amr-1", FaultKind.STALL, 6)])
        fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"}, faults=plan)
        audit = OrderAudit()
        task = fleet.manager.submit(haul())
        ticks = run_audited(fleet, audit, until=done(fleet, task), max_ticks=60)
        assert audit.problems == []
        assert 14 <= ticks <= 20

    def test_random_stalls_and_dropouts_do_not_stop_the_work(self, demo_wh):
        serials = ["amr-1", "amr-2", "amr-3"]
        plan = FaultPlan.seeded(serials, seed=11, ticks=300, rate=0.03, max_duration=6)
        assert len(plan) > 10
        fleet, _ = make_fleet(
            demo_wh, {"amr-1": "x0y0", "amr-2": "x4y0", "amr-3": "x8y0"}, faults=plan
        )
        tasks = [
            fleet.manager.submit(haul("x8y4", "x12y4")),
            fleet.manager.submit(haul("x4y8", "x0y8", priority=8)),
            fleet.manager.submit(haul("x16y0", "x12y8")),
            fleet.manager.submit(haul("x0y12", "x20y12")),
        ]
        audit = OrderAudit(lossy=True)  # a dropped link swallows messages
        frames = []
        run_audited(
            fleet,
            audit,
            until=done(fleet, *tasks),
            max_ticks=400,
            observe=lambda f: frames.append(nodes_of(f)),
        )
        assert audit.problems == []
        assert all(len(set(frame.values())) == len(frame) for frame in frames)


def test_a_robot_whose_link_drops_is_offline_until_it_returns(corridor_wh):
    fleet, events = make_fleet(
        corridor_wh, {"amr-1": "x0y0"}, config=settings(fleet={"park_idle": False})
    )
    fleet.run(2)
    assert fleet.manager.robot_status("amr-1") == "idle"
    fleet.manager.link_state("amr-1", online=False)
    assert fleet.manager.robot_status("amr-1") == "offline"
    assert fleet.manager.idle_robots() == []
    fleet.manager.link_state("amr-1", online=True)
    assert fleet.manager.robot_status("amr-1") == "idle"
