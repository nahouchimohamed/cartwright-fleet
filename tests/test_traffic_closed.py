"""Nodes that are closed from outside: nobody takes their lock."""

import pytest

from cartwright.events import DeadlockResolved, DeadlockUnresolved
from cartwright.map import Warehouse, Zone
from cartwright.traffic import TrafficController
from traffic_helpers import drive, line, trace


@pytest.fixture
def lone_robot(corridor_wh):
    traffic = TrafficController(corridor_wh)
    traffic.add_robot("amr-1", "x0y0")
    traffic.set_route("amr-1", line(0, 6))
    return traffic


def test_a_robot_stops_in_front_of_a_closed_node(lone_robot):
    lone_robot.set_closed({"x3y0"})
    lone_robot.step()
    assert lone_robot.released("amr-1") == ("x0y0", "x1y0", "x2y0")
    assert lone_robot.holder("x3y0") is None
    assert lone_robot.shut_in_front("amr-1") == "x3y0"


def test_waiting_for_a_closed_node_is_not_waiting_for_a_robot(lone_robot):
    lone_robot.set_closed({"x3y0"})
    drive(lone_robot, 10)
    assert lone_robot.position("amr-1") == "x2y0"
    assert lone_robot.blocked_by("amr-1") is None
    assert lone_robot.waiting_for("amr-1") is None
    assert lone_robot.wait_ticks("amr-1") == 0
    assert lone_robot.wait_for_graph() == {}


def test_the_robot_drives_on_when_the_node_opens(lone_robot):
    lone_robot.set_closed({"x3y0"})
    drive(lone_robot, 5)
    lone_robot.set_closed(())
    drive(lone_robot, 10)
    assert lone_robot.position("amr-1") == "x6y0"
    assert lone_robot.shut_in_front("amr-1") is None


def test_nothing_is_in_front_of_a_robot_that_can_drive(lone_robot):
    lone_robot.step()
    assert lone_robot.shut_in_front("amr-1") is None


def test_the_closed_set_is_replaced_not_added_to(lone_robot):
    lone_robot.set_closed({"x3y0"})
    lone_robot.set_closed({"x5y0"})
    assert lone_robot.closed == frozenset({"x5y0"})
    lone_robot.step()
    assert lone_robot.released("amr-1") == tuple(line(0, 4))


def test_closing_a_node_does_not_take_a_lock_back(lone_robot):
    lone_robot.step()
    assert lone_robot.released("amr-1") == tuple(line(0, 4))
    lone_robot.set_closed({"x3y0"})
    lone_robot.step()
    assert lone_robot.released("amr-1") == tuple(line(0, 4))
    assert lone_robot.holder("x3y0") == "amr-1"


def test_a_robot_that_stands_on_a_closed_node_can_leave(corridor_wh):
    traffic = TrafficController(corridor_wh)
    traffic.add_robot("amr-1", "x3y0")
    traffic.set_closed({"x3y0"})
    traffic.set_route("amr-1", line(3, 6))
    traffic.step()
    assert traffic.released("amr-1") == tuple(line(3, 6))


def test_a_zone_that_has_to_be_claimed_whole_is_not_entered_with_a_closed_node_in_it():
    wh = Warehouse(
        "pocket", ["..........", "#.########"], zones=[Zone("pocket", (1, 0, 1, 1), no_stop=True)]
    )
    traffic = TrafficController(wh)
    traffic.add_robot("amr-1", "x6y0")
    traffic.set_route("amr-1", ["x6y0", "x5y0", "x4y0", "x3y0", "x2y0", "x1y0", "x1y1"])
    traffic.set_closed({"x1y1"})
    drive(traffic, 10)
    assert traffic.position("amr-1") == "x2y0"
    assert traffic.shut_in_front("amr-1") == "x1y1"


def head_on(corridor_wh):
    traffic = TrafficController(corridor_wh)
    traffic.add_robot("a", "x0y0", priority=5)
    traffic.add_robot("b", "x6y0", priority=1)
    traffic.set_route("a", line(0, 6))
    traffic.set_route("b", line(6, 0))
    return traffic


def test_a_head_on_conflict_is_resolved_through_the_bay_while_it_is_open(corridor_wh):
    _, events = trace(head_on(corridor_wh), 40)
    resolved = [e for e in events if isinstance(e, DeadlockResolved)]
    assert [(e.victim, e.bay) for e in resolved] == [("a", "x3y1")]


def test_a_closed_bay_is_not_used_to_step_aside(corridor_wh):
    traffic = head_on(corridor_wh)
    traffic.set_closed({"x3y1"})
    _, events = trace(traffic, 40)
    assert not any(isinstance(e, DeadlockResolved) for e in events)
    assert len([e for e in events if isinstance(e, DeadlockUnresolved)]) == 1


def test_a_robot_in_the_bay_waits_while_the_way_back_is_closed(corridor_wh):
    traffic = head_on(corridor_wh)
    for _ in range(40):
        drive(traffic, 1)
        if traffic.position("a") == "x3y1" and traffic.position("b") == "x3y0":
            break
    assert traffic.detour("a") is not None
    traffic.set_closed({"x4y0"})  # on the way back to x6, behind the robot that is passing
    drive(traffic, 10)
    assert traffic.position("b") == "x0y0"
    assert traffic.position("a") == "x3y1"
    assert traffic.detour("a") is not None
    traffic.set_closed(())
    drive(traffic, 10)
    assert traffic.position("a") == "x6y0"
    assert traffic.detour("a") is None
