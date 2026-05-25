import pytest

from cartwright.events import DeadlockResolved
from cartwright.map import Warehouse
from cartwright.routing import route_through
from cartwright.traffic import TrafficController, TrafficError
from traffic_helpers import drive, line, trace


@pytest.fixture
def lone(corridor_wh):
    traffic = TrafficController(corridor_wh)
    traffic.add_robot("amr-1", "x0y0")
    traffic.set_route("amr-1", line(0, 6))
    return traffic


def test_route_accessors_describe_the_whole_route(lone):
    assert lone.route("amr-1") == tuple(line(0, 6))
    assert lone.route_index("amr-1") == 0
    assert lone.held_end("amr-1") == 0
    lone.step()
    assert lone.held_end("amr-1") == 4
    lone.advance_to("amr-1", 2)
    assert lone.route_index("amr-1") == 2
    assert lone.route("amr-1") == tuple(line(0, 6))
    assert lone.position("amr-1") == "x2y0"


def test_advance_to_unlocks_the_nodes_behind(lone):
    lone.step()
    lone.advance_to("amr-1", 3)
    assert lone.holder("x1y0") is None and lone.holder("x2y0") is None
    assert lone.holder("x3y0") == "amr-1"


def test_advance_to_the_current_index_changes_nothing(lone):
    lone.step()
    lone.advance_to("amr-1", 0)
    assert lone.route_index("amr-1") == 0 and lone.holder("x0y0") == "amr-1"


def test_advance_to_cannot_go_back_or_past_the_released_nodes(lone):
    lone.step()
    lone.advance_to("amr-1", 2)
    with pytest.raises(TrafficError, match="cannot move to route index 1"):
        lone.advance_to("amr-1", 1)
    with pytest.raises(TrafficError, match="beyond its released nodes"):
        lone.advance_to("amr-1", 5)
    with pytest.raises(TrafficError, match="cannot move to route index 9"):
        lone.advance_to("amr-1", 9)


def test_advance_to_tells_repeated_nodes_apart(corridor_wh):
    traffic = TrafficController(corridor_wh, lookahead=8)
    traffic.add_robot("amr-1", "x2y0")
    route = ["x2y0", "x3y0", "x4y0", "x3y0", "x2y0"]
    traffic.set_route("amr-1", route)
    traffic.step()
    traffic.advance_to("amr-1", 4)
    assert traffic.position("amr-1") == "x2y0" and traffic.route_index("amr-1") == 4


@pytest.fixture
def spurs():
    """A corridor with a spur under every other cell and open ends."""
    return Warehouse("spurs", [".........", "#.#.#.#.#"])


@pytest.fixture
def crossing(spurs):
    """amr-2 has to visit a stop in a spur while amr-1 comes the other way and parks in a spur."""
    traffic = TrafficController(spurs)
    traffic.add_robot("amr-1", "x1y0", priority=5)
    traffic.add_robot("amr-2", "x7y0", priority=1)
    traffic.set_route("amr-1", [*line(1, 7), "x7y1"])
    stops = ["x5y1", "x1y0"]
    itinerary = route_through(spurs, "x7y0", stops)
    traffic.set_route("amr-2", list(itinerary.nodes), waypoints=stops)
    return traffic


def first_detour(traffic, ticks=40):
    for _ in range(ticks):
        drive(traffic, 1)
        found = traffic.detour("amr-2")
        if found is not None:
            return found
    return None


def test_a_detour_still_visits_the_stops_that_were_not_reached(crossing):
    frames, events = trace(crossing, 40)
    assert [e.victim for e in events if isinstance(e, DeadlockResolved)] == ["amr-2"]
    visited = [frame["amr-2"] for frame in frames]
    assert visited.index("x5y1") > visited.index("x8y0")
    assert frames[-1] == {"amr-1": "x7y1", "amr-2": "x1y0"}


def test_the_detour_remembers_the_pending_stops(crossing):
    seen = first_detour(crossing)
    assert seen is not None
    assert seen.via == ("x5y1", "x1y0") and seen.goal == "x1y0"


def test_without_waypoints_a_detour_resumes_to_the_end_of_the_route(spurs):
    traffic = TrafficController(spurs)
    traffic.add_robot("amr-1", "x1y0", priority=5)
    traffic.add_robot("amr-2", "x7y0", priority=1)
    traffic.set_route("amr-1", [*line(1, 7), "x7y1"])
    traffic.set_route("amr-2", line(7, 1))
    assert first_detour(traffic).via == ("x1y0",)


def test_stops_already_passed_are_not_visited_again(spurs):
    traffic = TrafficController(spurs)
    traffic.add_robot("amr-1", "x1y0", priority=5)
    traffic.add_robot("amr-2", "x7y0", priority=1)
    traffic.set_route("amr-1", [*line(1, 7), "x7y1"])
    traffic.set_route("amr-2", line(7, 1), waypoints=["x7y0", "x1y0"])
    assert first_detour(traffic).via == ("x1y0",)


def test_a_stop_behind_the_robot_does_not_hide_the_stops_ahead(spurs):
    traffic = TrafficController(spurs)
    traffic.add_robot("amr-1", "x1y0", priority=5)
    traffic.add_robot("amr-2", "x7y0", priority=1)
    traffic.set_route("amr-1", [*line(1, 7), "x7y1"])
    # The route was planned again after the robot visited x8y0, so that stop is not on it.
    stops = ["x8y0", "x5y1", "x1y0"]
    itinerary = route_through(spurs, "x7y0", stops[1:])
    traffic.set_route("amr-2", list(itinerary.nodes), waypoints=stops)
    assert first_detour(traffic).via == ("x5y1", "x1y0")
