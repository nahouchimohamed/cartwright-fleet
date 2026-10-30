"""Robots that have an order but stop getting anywhere are reported, with a reason."""

import pytest

from cartwright.events import RobotRecovered, RobotStuck
from cartwright.sim import Fault, FaultKind, FaultPlan
from cartwright.tasks import Task, TaskState
from fleet_helpers import events_of, make_fleet, settings

QUICK = settings(fleet={"stuck_warning_s": 5, "stuck_critical_s": 15, "park_idle": False})


def haul():
    return Task.transport("x8y4", "x20y12")


def drive(fleet, task, *, max_ticks=200):
    fleet.run_until(lambda: task.state is TaskState.DONE, max_ticks=max_ticks)


def trouble(events):
    return [e for e in events if isinstance(e, (RobotStuck, RobotRecovered))]


class TestReports:
    @pytest.mark.parametrize(
        ("kind", "reason", "detail"),
        [
            (FaultKind.STALL, "obstacle", "something blocks the way"),
            (FaultKind.FATAL, "error", "injected fatal fault"),
        ],
    )
    def test_a_robot_that_stops_is_reported_with_the_reason_it_gives(
        self, demo_wh, kind, reason, detail
    ):
        plan = FaultPlan([Fault(8, "amr-1", kind, 24)])
        fleet, events = make_fleet(demo_wh, {"amr-1": "x0y0"}, config=QUICK, faults=plan)
        task = fleet.manager.submit(haul())
        drive(fleet, task)
        warning, critical, recovered = trouble(events)
        assert (warning.level, warning.reason, warning.detail) == ("warning", reason, detail)
        assert (critical.level, critical.reason) == ("critical", reason)
        assert (warning.stuck_s, critical.stuck_s) == (5.0, 15.0)
        assert warning.task_id == critical.task_id == task.id
        assert isinstance(recovered, RobotRecovered) and recovered.stuck_s > critical.stuck_s

    def test_a_robot_that_stopped_reporting_ends_up_offline(self, demo_wh):
        plan = FaultPlan([Fault(8, "amr-1", FaultKind.OFFLINE, 24)])
        fleet, events = make_fleet(demo_wh, {"amr-1": "x0y0"}, config=QUICK, faults=plan)
        drive(fleet, fleet.manager.submit(haul()))
        _, critical, recovered = trouble(events)
        assert (critical.level, critical.reason) == ("critical", "offline")
        assert critical.node is not None
        assert isinstance(recovered, RobotRecovered)

    def test_the_warning_comes_before_the_critical_level_and_neither_repeats(self, demo_wh):
        plan = FaultPlan([Fault(8, "amr-1", FaultKind.FATAL, 60)])
        fleet, events = make_fleet(demo_wh, {"amr-1": "x0y0"}, config=QUICK, faults=plan)
        task = fleet.manager.submit(haul())
        drive(fleet, task, max_ticks=300)
        levels = [e.level for e in events_of(events, RobotStuck)]
        assert levels == ["warning", "critical"]

    def test_the_manager_lists_the_robots_that_are_stuck_now(self, demo_wh):
        plan = FaultPlan([Fault(8, "amr-1", FaultKind.FATAL, 60)])
        fleet, _ = make_fleet(demo_wh, {"amr-1": "x0y0"}, config=QUICK, faults=plan)
        fleet.manager.submit(haul())
        assert fleet.manager.health.stuck() == {}
        fleet.run_until(lambda: bool(fleet.manager.health.stuck()), max_ticks=40)
        stuck = fleet.manager.health.stuck()["amr-1"]
        assert (stuck.level, stuck.reason) == ("warning", "error")
        fleet.run_until(lambda: not fleet.manager.health.stuck(), max_ticks=120)


class TestNoFalseAlarms:
    def test_a_robot_that_keeps_moving_is_never_reported(self, demo_wh):
        fleet, events = make_fleet(demo_wh, {"amr-1": "x0y0"}, config=QUICK)
        drive(fleet, fleet.manager.submit(haul()))
        assert trouble(events) == []

    def test_a_robot_without_an_order_is_never_reported(self, demo_wh):
        fleet, events = make_fleet(demo_wh, {"amr-1": "x0y0"}, config=QUICK)
        fleet.run(60)
        assert trouble(events) == []

    def test_a_paused_robot_is_not_stuck(self, demo_wh):
        fleet, events = make_fleet(demo_wh, {"amr-1": "x0y0"}, config=QUICK)
        task = fleet.manager.submit(haul())
        fleet.run(6)
        fleet.manager.pause("amr-1")
        fleet.run(40)
        fleet.manager.resume("amr-1")
        drive(fleet, task)
        assert trouble(events) == []

    def test_a_robot_waiting_for_a_picker_is_not_stuck(self, corridor_wh):
        fleet, events = make_fleet(corridor_wh, {"amr-1": "x0y0"}, config=QUICK)
        task = fleet.manager.submit(Task.pick_assist([("x2y0", "SKU-1", 1)], "x6y0"))
        fleet.run_until(
            lambda: fleet.manager.awaiting_confirmation(task.id) is not None, max_ticks=40
        )
        fleet.run(60)
        fleet.manager.confirm(task.id)
        drive(fleet, task, max_ticks=80)
        assert trouble(events) == []

    def test_the_clock_starts_again_after_a_pause(self, demo_wh):
        plan = FaultPlan([Fault(30, "amr-1", FaultKind.FATAL, 8)])
        fleet, events = make_fleet(demo_wh, {"amr-1": "x0y0"}, config=QUICK, faults=plan)
        task = fleet.manager.submit(haul())
        fleet.run(26)
        fleet.manager.pause("amr-1")
        fleet.run(10)
        fleet.manager.resume("amr-1")
        drive(fleet, task)
        assert events_of(events, RobotStuck) == []


class TestReasons:
    def test_a_robot_behind_a_stopped_one_is_blocked_by_it(self, corridor_wh):
        plan = FaultPlan([Fault(3, "amr-1", FaultKind.FATAL, 60)])
        fleet, events = make_fleet(
            corridor_wh, {"amr-1": "x2y0", "amr-2": "x0y0"}, config=QUICK, faults=plan
        )
        fleet.manager.submit(Task.transport("x3y0", "x6y0"))
        fleet.manager.submit(Task.transport("x1y0", "x5y0"))
        fleet.run(30)
        by_robot = {e.serial: e for e in events_of(events, RobotStuck)}
        assert by_robot["amr-1"].reason == "error"
        assert (by_robot["amr-2"].reason, by_robot["amr-2"].detail) == ("blocked", "amr-1")

    def test_a_robot_that_has_to_wait_for_a_closed_node_says_which(self, corridor_wh):
        fleet, events = make_fleet(corridor_wh, {"amr-1": "x0y0"}, config=QUICK)
        fleet.manager.submit(Task.transport("x1y0", "x6y0"))
        fleet.run(2)
        fleet.manager.block("x4y0")
        fleet.run(30)
        (stuck, *_) = events_of(events, RobotStuck)
        assert (stuck.reason, stuck.detail) == ("closed_node", "x4y0")


def test_a_task_that_ends_while_the_robot_is_stuck_ends_the_alert(demo_wh):
    plan = FaultPlan([Fault(8, "amr-1", FaultKind.FATAL, 200)])
    fleet, events = make_fleet(demo_wh, {"amr-1": "x0y0"}, config=QUICK, faults=plan)
    task = fleet.manager.submit(haul())
    fleet.run_until(lambda: bool(fleet.manager.health.stuck()), max_ticks=40)
    fleet.manager.cancel(task.id)
    fleet.run(3)
    assert [type(e) for e in trouble(events)] == [RobotStuck, RobotRecovered]
    assert fleet.manager.health.stuck() == {}
