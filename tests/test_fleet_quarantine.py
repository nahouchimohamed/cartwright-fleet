"""Robots that keep reporting fatal errors are given no more work."""

import pytest

from cartwright.events import RobotQuarantined, RobotReleased
from cartwright.fleet import ClaimRejected
from cartwright.fleet.registry import UnknownRobot
from cartwright.sim import Fault, FaultKind, FaultPlan
from cartwright.tasks import Task, TaskState
from fleet_helpers import events_of, make_fleet, settings, yard

CONFIG = settings(fleet={"park_idle": False})


def faults(*ticks, serial="amr-1", length=3):
    return FaultPlan([Fault(tick, serial, FaultKind.FATAL, length) for tick in ticks])


def small_job(pickup="x1y0", dropoff="x5y0"):
    return Task.transport(pickup, dropoff)


def quarantined(events):
    return events_of(events, RobotQuarantined)


class TestAfterRepeatedFaults:
    def test_three_fatal_errors_in_a_row_take_the_robot_out_of_service(self, corridor_wh):
        fleet, events = make_fleet(
            corridor_wh, {"amr-1": "x0y0"}, config=CONFIG, faults=faults(5, 15, 25)
        )
        fleet.run(40)
        (event,) = quarantined(events)
        assert (event.serial, event.reason, event.faults) == ("amr-1", "faults", 3)
        assert 25 <= event.at_s <= 27
        assert "amr-1" in fleet.manager.quarantine
        assert fleet.manager.robot_status("amr-1") == "quarantined"

    def test_two_are_not_enough(self, corridor_wh):
        fleet, events = make_fleet(
            corridor_wh, {"amr-1": "x0y0"}, config=CONFIG, faults=faults(5, 15)
        )
        fleet.run(40)
        assert quarantined(events) == []
        assert fleet.manager.robot_status("amr-1") == "idle"

    def test_one_long_error_counts_once(self, corridor_wh):
        fleet, events = make_fleet(
            corridor_wh, {"amr-1": "x0y0"}, config=CONFIG, faults=faults(5, length=40)
        )
        fleet.run(60)
        assert quarantined(events) == []

    def test_errors_spread_over_too_long_a_time_do_not_add_up(self, corridor_wh):
        config = settings(fleet={"park_idle": False, "quarantine_window_s": 30})
        fleet, events = make_fleet(
            corridor_wh, {"amr-1": "x0y0"}, config=config, faults=faults(5, 40, 75)
        )
        fleet.run(100)
        assert quarantined(events) == []

    def test_a_quarantine_count_of_zero_switches_it_off(self, corridor_wh):
        config = settings(fleet={"park_idle": False, "quarantine_after": 0})
        fleet, events = make_fleet(
            corridor_wh, {"amr-1": "x0y0"}, config=config, faults=faults(5, 15, 25, 35, 45)
        )
        fleet.run(60)
        assert quarantined(events) == []

    def test_only_the_robot_with_the_errors_is_quarantined(self, corridor_wh):
        fleet, events = make_fleet(
            corridor_wh,
            {"amr-1": "x0y0", "amr-2": "x6y0"},
            config=CONFIG,
            faults=faults(5, 15, 25),
        )
        fleet.run(40)
        assert [e.serial for e in quarantined(events)] == ["amr-1"]
        assert fleet.manager.robot_status("amr-2") == "idle"


class TestWhatItMeans:
    def test_a_quarantined_robot_is_given_no_work_and_the_others_take_it(self, corridor_wh):
        fleet, _ = make_fleet(
            corridor_wh,
            {"amr-1": "x0y0", "amr-2": "x6y0"},
            config=CONFIG,
            faults=faults(2, 8, 14),
        )
        fleet.run(20)
        assert "amr-1" in fleet.manager.quarantine
        tasks = [fleet.manager.submit(small_job("x4y0", "x5y0")) for _ in range(3)]
        fleet.run_until(lambda: all(t.state is TaskState.DONE for t in tasks), max_ticks=200)
        assert {t.robot for t in tasks} == {"amr-2"}

    def test_a_quarantined_robot_is_not_sent_to_a_charger_or_a_standby_cell(self):
        config = settings(fleet={"park_idle": True})
        fleet, _ = make_fleet(
            yard(),
            {"amr-1": "x5y0"},
            config=config,
            robot_options={"amr-1": {"battery": 0.2}},
        )
        fleet.run(1)
        fleet.manager.quarantine_robot("amr-1")
        fleet.run(40)
        assert fleet.hub.robot("amr-1").node == "x5y0"
        assert fleet.manager.tasks() == []

    def test_it_keeps_driving_the_order_it_already_had(self, corridor_wh):
        fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"}, config=CONFIG)
        first = fleet.manager.submit(small_job())
        fleet.run_until(lambda: first.state is TaskState.IN_PROGRESS, max_ticks=20)
        fleet.manager.quarantine_robot("amr-1")
        fleet.run_until(lambda: first.state is TaskState.DONE, max_ticks=60)
        second = fleet.manager.submit(small_job("x2y0", "x6y0"))
        fleet.run(30)
        assert second.state is TaskState.QUEUED

    def test_it_cannot_be_given_a_task_by_hand_either(self, corridor_wh):
        fleet, _ = make_fleet(
            corridor_wh,
            {"amr-1": "x0y0"},
            config=settings(fleet={"dispatch": "claim", "park_idle": False}),
        )
        task = fleet.manager.submit(small_job())
        fleet.run(2)
        fleet.manager.quarantine_robot("amr-1")
        with pytest.raises(ClaimRejected, match="not available"):
            fleet.manager.claim(task.id, "amr-1")


class TestByHand:
    def test_an_operator_can_take_a_robot_out_of_service(self, corridor_wh):
        fleet, events = make_fleet(corridor_wh, {"amr-1": "x0y0"}, config=CONFIG)
        fleet.run(2)
        quarantine = fleet.manager.quarantine_robot("amr-1")
        assert quarantine.reason == "operator" and quarantine.faults == 0
        (event,) = quarantined(events)
        assert (event.serial, event.reason) == ("amr-1", "operator")

    def test_doing_it_twice_changes_nothing(self, corridor_wh):
        fleet, events = make_fleet(corridor_wh, {"amr-1": "x0y0"}, config=CONFIG)
        fleet.run(2)
        first = fleet.manager.quarantine_robot("amr-1")
        fleet.run(5)
        assert fleet.manager.quarantine_robot("amr-1") == first
        assert len(quarantined(events)) == 1

    def test_an_unknown_robot_cannot_be_quarantined_or_released(self, corridor_wh):
        fleet, _ = make_fleet(corridor_wh, {"amr-1": "x0y0"}, config=CONFIG)
        with pytest.raises(UnknownRobot):
            fleet.manager.quarantine_robot("amr-9")
        with pytest.raises(UnknownRobot):
            fleet.manager.release_robot("amr-9")

    def test_a_released_robot_takes_work_again(self, corridor_wh):
        fleet, events = make_fleet(corridor_wh, {"amr-1": "x0y0"}, config=CONFIG)
        fleet.run(2)
        fleet.manager.quarantine_robot("amr-1")
        task = fleet.manager.submit(small_job())
        fleet.run(10)
        assert task.state is TaskState.QUEUED
        assert fleet.manager.release_robot("amr-1") is True
        fleet.run_until(lambda: task.state is TaskState.DONE, max_ticks=60)
        (released,) = events_of(events, RobotReleased)
        assert released.serial == "amr-1" and released.quarantined_s >= 10
        assert "amr-1" not in fleet.manager.quarantine

    def test_releasing_a_robot_that_is_not_quarantined_does_nothing(self, corridor_wh):
        fleet, events = make_fleet(corridor_wh, {"amr-1": "x0y0"}, config=CONFIG)
        fleet.run(2)
        assert fleet.manager.release_robot("amr-1") is False
        assert events_of(events, RobotReleased) == []

    def test_a_released_robot_starts_counting_errors_from_zero(self, corridor_wh):
        fleet, events = make_fleet(
            corridor_wh, {"amr-1": "x0y0"}, config=CONFIG, faults=faults(5, 15, 25, 45, 55)
        )
        fleet.run_until(lambda: "amr-1" in fleet.manager.quarantine, max_ticks=40)
        fleet.manager.release_robot("amr-1")
        fleet.run(50)
        assert len(quarantined(events)) == 1, "two more errors are not three"
