"""A route that crosses a node closed after it was planned is taken round it."""

import pytest

from cartwright.map import Warehouse
from cartwright.traffic import TrafficController
from traffic_helpers import drive, line


@pytest.fixture
def two_aisles():
    return Warehouse("two-aisles", ["......", "......"])


def short_sighted(wh, start="x0y0", goal=5):
    """One robot that is released two nodes ahead of itself."""
    traffic = TrafficController(wh, lookahead=2)
    traffic.add_robot("amr-1", start)
    traffic.set_route("amr-1", line(0, goal))
    traffic.step()
    return traffic


def test_a_closed_node_in_the_horizon_is_driven_round(two_aisles):
    traffic = short_sighted(two_aisles)
    assert traffic.released("amr-1") == ("x0y0", "x1y0", "x2y0")
    traffic.set_closed({"x4y0"})
    result = traffic.step()
    assert result.rerouted == ("amr-1",)
    route = traffic.route("amr-1")
    assert "x4y0" not in route
    assert route[:3] == ("x0y0", "x1y0", "x2y0")
    assert route[-1] == "x5y0"
    assert all(two_aisles.has_edge(a, b) for a, b in zip(route, route[1:], strict=False))


def test_the_released_base_is_not_touched(two_aisles):
    traffic = short_sighted(two_aisles)
    before = traffic.released("amr-1")
    traffic.set_closed({"x4y0"})
    result = traffic.step()
    assert traffic.released("amr-1") == before
    assert result.stranded == ()


def test_the_reroute_is_reported_once(two_aisles):
    traffic = short_sighted(two_aisles)
    traffic.set_closed({"x4y0"})
    reroutes = [r.rerouted for r in (traffic.step() for _ in range(5)) if r.rerouted]
    assert reroutes == [("amr-1",)]


def test_the_robot_gets_there_by_the_new_route(two_aisles):
    traffic = short_sighted(two_aisles)
    traffic.set_closed({"x4y0"})
    for _ in range(20):
        drive(traffic, 1)
    assert traffic.position("amr-1") == "x5y0"


def test_a_closed_node_off_the_route_changes_nothing(two_aisles):
    traffic = short_sighted(two_aisles)
    traffic.set_closed({"x4y1"})
    result = traffic.step()
    assert result.rerouted == ()
    assert traffic.route("amr-1") == tuple(line(0, 5))


def test_with_no_way_round_the_route_stays_and_the_robot_waits(corridor_wh):
    traffic = TrafficController(corridor_wh, lookahead=2)
    traffic.add_robot("amr-1", "x0y0")
    traffic.set_route("amr-1", line(0, 6))
    traffic.step()
    traffic.set_closed({"x4y0"})
    for _ in range(5):
        assert traffic.step().rerouted == ()
        drive(traffic, 1)
    assert traffic.position("amr-1") == "x3y0"
    assert traffic.route("amr-1") == tuple(line(0, 6))
    traffic.set_closed(())
    for _ in range(10):
        drive(traffic, 1)
    assert traffic.position("amr-1") == "x6y0"


def test_the_stops_beyond_the_closed_node_are_still_visited_in_order(two_aisles):
    traffic = TrafficController(two_aisles, lookahead=2)
    traffic.add_robot("amr-1", "x0y0")
    traffic.set_route("amr-1", line(0, 5), waypoints=["x3y0", "x5y0"])
    traffic.step()
    traffic.set_closed({"x4y0"})
    traffic.step()
    route = traffic.route("amr-1")
    assert "x4y0" not in route
    assert route.index("x3y0") < route.index("x5y0")
    assert route[-1] == "x5y0"


def test_a_stop_on_the_closed_node_leaves_the_route_alone(two_aisles):
    traffic = short_sighted(two_aisles, goal=4)
    traffic.set_closed({"x4y0"})
    assert traffic.step().rerouted == ()
    assert traffic.route("amr-1") == tuple(line(0, 4))


def test_a_robot_with_a_closed_node_in_its_released_base_is_stranded(corridor_wh):
    traffic = TrafficController(corridor_wh)
    traffic.add_robot("amr-1", "x0y0")
    traffic.set_route("amr-1", line(0, 6))
    traffic.step()
    assert traffic.released("amr-1") == tuple(line(0, 4))
    traffic.set_closed({"x3y0"})
    result = traffic.step()
    assert result.stranded == ("amr-1",)
    assert result.rerouted == ()
    assert traffic.released("amr-1") == tuple(line(0, 4))


def test_a_robot_is_not_stranded_by_the_node_it_stands_on_or_has_passed(corridor_wh):
    traffic = TrafficController(corridor_wh)
    traffic.add_robot("amr-1", "x0y0")
    traffic.set_route("amr-1", line(0, 6))
    traffic.step()
    traffic.advance("amr-1", "x3y0")
    traffic.set_closed({"x3y0"})
    assert traffic.step().stranded == ()
    traffic.set_closed({"x1y0"})
    assert traffic.step().stranded == ()


def test_nobody_is_stranded_when_nothing_is_closed(corridor_wh):
    traffic = TrafficController(corridor_wh)
    traffic.add_robot("amr-1", "x0y0")
    traffic.set_route("amr-1", line(0, 6))
    assert traffic.step().stranded == ()
