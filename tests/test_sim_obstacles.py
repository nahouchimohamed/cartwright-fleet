"""Something lies on a node: robots stop in front of it and say so."""

import pytest

from cartwright.fleet import OrderBuilder
from cartwright.sim import InProcessHub, SimRobot
from sim_helpers import errors_of, run, send_order

ROUTE = [f"x{i}y0" for i in range(7)]


@pytest.fixture
def builder(corridor_wh):
    return OrderBuilder(corridor_wh)


@pytest.fixture
def driver(corridor_wh, builder):
    robot = SimRobot("amr-1", corridor_wh, "x0y0")
    send_order(robot, builder.new_order("amr-1", "ord-1", ROUTE, 6, {}, 0.0))
    return robot


def test_the_robot_stops_in_front_of_an_obstacle(driver):
    driver.obstacles.add("x3y0")
    steps = run(driver, 6)
    assert [s.last_node_id for s in steps] == ["x1y0", "x2y0", "x2y0", "x2y0", "x2y0", "x2y0"]
    assert [s.driving for s in steps] == [True, True, False, False, False, False]


def test_it_reports_which_node_is_in_the_way(driver):
    driver.obstacles.add("x3y0")
    steps = run(driver, 4)
    assert errors_of(steps[0]) == errors_of(steps[1]) == []
    reported = steps[3].errors
    assert [e.error_type for e in reported] == ["obstacle"]
    assert [(r.reference_key, r.reference_value) for r in reported[0].error_references] == [
        ("nodeId", "x3y0")
    ]


def test_it_drives_on_once_the_obstacle_is_gone(driver):
    driver.obstacles.add("x3y0")
    run(driver, 5)
    driver.obstacles.clear()
    steps = run(driver, 5, start_s=6.0)
    assert errors_of(steps[0]) == []
    assert [s.last_node_id for s in steps] == ["x3y0", "x4y0", "x5y0", "x6y0", "x6y0"]


def test_an_obstacle_off_the_route_changes_nothing(driver):
    driver.obstacles.add("x3y1")
    steps = run(driver, 7)
    assert steps[-1].last_node_id == "x6y0"
    assert all(errors_of(s) == [] for s in steps)


def test_a_robot_that_has_passed_the_node_is_not_affected(driver):
    run(driver, 5)
    driver.obstacles.add("x2y0")
    steps = run(driver, 2, start_s=6.0)
    assert all(errors_of(s) == [] for s in steps)


def test_a_robot_with_nothing_to_do_reports_no_obstacle(corridor_wh):
    robot = SimRobot("amr-1", corridor_wh, "x0y0")
    robot.obstacles.add("x1y0")
    assert all(errors_of(s) == [] for s in run(robot, 3))


def test_the_hub_gives_every_robot_the_same_obstacles(corridor_wh, builder):
    hub = InProcessHub()
    first = hub.add(SimRobot("amr-1", corridor_wh, "x0y0"))
    second = hub.add(SimRobot("amr-2", corridor_wh, "x6y0"))
    hub.place_obstacle("x3y0")
    assert first.obstacles == second.obstacles == {"x3y0"}
    hub.clear_obstacle("x3y0")
    assert first.obstacles == second.obstacles == set()
